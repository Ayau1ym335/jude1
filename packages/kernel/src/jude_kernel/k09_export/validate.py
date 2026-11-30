"""FN-KEX-02 Validate manifest against the published schema (ALG-52; INT-05, FR-103).

The release gate for the manifest file. The bytes that will be released are checked before
release; any failure means ``MANIFEST_INVALID`` and the export is not released (FN-EXP-02).

Checks, in order:
1. **The file is JSON.** It must be UTF-8 and strict JSON: no duplicate keys, no NaN or
   Infinity (``jcs.parse_json``).
2. **The document validates against the published schema** jude-manifest/0.1
   (``packages/kernel/schemas/jude-manifest-0.1.schema.json``, identical to
   ``MANIFEST_SCHEMA``; JSON Schema 2020-12). Every violation is reported with its JSON
   pointer, sorted, up to 100.
3. **The bytes are canonical**, i.e. equal to JCS of the document (RFC 8785). FN-KEX-01
   writes the manifest canonically and its ``manifest_sha`` is the hash of those bytes, so a
   reformatted file is not the manifest that was built.

The result is ``{valid, errors[]}``. Nothing is repaired or defaulted.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

import jsonschema

from jude_kernel.core.errors import KernelContractError
from jude_kernel.k08_replay.jcs import jcs_bytes, parse_json
from jude_kernel.k09_export.manifest_schema import MANIFEST_SCHEMA

MANIFEST_INVALID: Final = "MANIFEST_INVALID"
MAX_ERRORS: Final = 100


@dataclass(frozen=True)
class ManifestCheck:
    valid: bool
    errors: tuple[dict[str, str], ...] = field(default=())

    @property
    def reason_code(self) -> str | None:
        return None if self.valid else MANIFEST_INVALID

    def as_json(self) -> dict[str, Any]:
        return {"valid": self.valid, "errors": [dict(e) for e in self.errors]}


def _pointer(path: Any) -> str:
    """RFC 6901: the document root is "", a member is "/name" (with ~ and / escaped)."""
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in path)


def validate_manifest(data: bytes, schema: Mapping[str, Any] = MANIFEST_SCHEMA) -> ManifestCheck:
    """FN-KEX-02: is ``data`` a canonical jude-manifest/0.1 document?"""
    if not isinstance(data, bytes | bytearray):
        raise KernelContractError("data: the manifest file bytes are required")
    try:
        document = parse_json(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, KernelContractError) as exc:
        reason = "not UTF-8" if isinstance(exc, UnicodeDecodeError) else str(exc)
        return ManifestCheck(False, ({"pointer": "", "message": f"not a JSON file: {reason}"},))
    validator = jsonschema.Draft202012Validator(dict(schema))
    found = sorted(
        ({"pointer": _pointer(e.absolute_path), "message": e.message}
         for e in validator.iter_errors(document)),
        key=lambda e: (e["pointer"], e["message"]),
    )  # fmt: skip
    if found:
        return ManifestCheck(False, tuple(found[:MAX_ERRORS]))
    if jcs_bytes(document) != bytes(data):
        message = "not canonical JSON (RFC 8785): not the bytes FN-KEX-01 built"
        return ManifestCheck(False, ({"pointer": "", "message": message},))
    return ManifestCheck(True)

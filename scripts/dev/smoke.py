"""Smoke check of the running stack through the C0 proxy (XC-FND-02, CI smoke job).

Every endpoint below must answer HTTP 200. Container health (incl. worker,
postgres, storage fake) is checked by `docker compose up --wait` beforehand.

Usage: python scripts/dev/smoke.py [--base-url http://127.0.0.1:8080]
Exit code 0 = all endpoints 200, 1 = at least one failure.
"""

import argparse
import sys
import urllib.error
import urllib.request

CHECKS: tuple[tuple[str, str], ...] = (
    ("proxy", "/healthz"),
    ("api", "/api/v1/health"),
    ("web", "/"),
)


def probe(url: str, timeout_s: float) -> int | str:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as response:
            return int(response.status)
    except urllib.error.HTTPError as error:
        return error.code
    except (urllib.error.URLError, OSError) as error:
        return f"unreachable ({error})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args(argv)

    failures = 0
    for service, path in CHECKS:
        result = probe(args.base_url.rstrip("/") + path, args.timeout)
        ok = result == 200
        failures += not ok
        print(f"{'OK  ' if ok else 'FAIL'} {service:<6} {path} -> {result}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

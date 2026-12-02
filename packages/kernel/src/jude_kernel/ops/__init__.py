"""Thin registry entries (DS-03) for ops whose implementing package imports ``core``.

``core.registry`` imports every op spec when it builds ``REGISTRY``. A spec inside a package
such as ``k02_validate`` would run that package's ``__init__`` while ``core`` is still
initialising, and the package imports ``core`` and ``shared`` back: an import cycle. The specs
here import only ``core``, and each op function loads its implementation when it runs.
"""

# Initialise core (and with it the registry, which imports the specs below) before any spec
# module, whichever kernel module is imported first.
import jude_kernel.core  # noqa: F401

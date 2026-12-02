# Initialise core (and so the registry, which imports the specs below) before any spec module,
# whichever module of the kernel is imported first.
import jude_kernel.core  # noqa: F401

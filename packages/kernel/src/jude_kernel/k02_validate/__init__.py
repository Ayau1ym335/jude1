"""K02 validate: integrity and validity checks of a mesh (pure functions on arrays)."""

from jude_kernel.k02_validate.self_intersection import (
    SELF_INTERSECTION_TIMEOUT,
    SelfIntersectionReport,
    rational_pair,
    self_intersections,
)

__all__ = [
    "SELF_INTERSECTION_TIMEOUT",
    "SelfIntersectionReport",
    "rational_pair",
    "self_intersections",
]

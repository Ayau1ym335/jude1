"""K02 validate: integrity and validity checks of a mesh (pure functions on arrays)."""

from jude_kernel.k02_validate.self_intersection import (
    SELF_INTERSECTION_TIMEOUT,
    SelfIntersectionReport,
    rational_pair,
    self_intersections,
)
from jude_kernel.k02_validate.topology import BoundaryLoop, TopologyReport, edge_topology

__all__ = [
    "SELF_INTERSECTION_TIMEOUT",
    "BoundaryLoop",
    "SelfIntersectionReport",
    "TopologyReport",
    "edge_topology",
    "rational_pair",
    "self_intersections",
]

"""K02 validate: integrity and validity checks of a mesh (pure functions on arrays)."""

from jude_kernel.k02_validate.closure import ClosureMetrics, closure_metrics
from jude_kernel.k02_validate.components import Component, ComponentsReport, connected_components
from jude_kernel.k02_validate.degenerate import EPSILON_AREA_MM2, DegenerateReport, degenerate_faces
from jude_kernel.k02_validate.self_intersection import (
    SELF_INTERSECTION_TIMEOUT,
    SelfIntersectionReport,
    rational_pair,
    self_intersections,
)
from jude_kernel.k02_validate.solid import SolidCheck, ValidityReport, validate_solid
from jude_kernel.k02_validate.topology import BoundaryLoop, TopologyReport, edge_topology
from jude_kernel.k02_validate.winding import (
    ComponentOrientation,
    OrientationReport,
    orientation,
)

__all__ = [
    "EPSILON_AREA_MM2",
    "SELF_INTERSECTION_TIMEOUT",
    "BoundaryLoop",
    "ClosureMetrics",
    "Component",
    "ComponentOrientation",
    "ComponentsReport",
    "DegenerateReport",
    "OrientationReport",
    "SelfIntersectionReport",
    "SolidCheck",
    "TopologyReport",
    "ValidityReport",
    "closure_metrics",
    "connected_components",
    "degenerate_faces",
    "edge_topology",
    "orientation",
    "rational_pair",
    "self_intersections",
    "validate_solid",
]

"""DEC-025 accuracy tolerances: the only tolerances the kernel may use (no ad-hoc epsilons).

They are decided values (DEC-025, TD-21), not clinical or configurable ones. A new tolerance
needs a decision record first.
"""

from typing import Final

# Geometric accuracy budget e of the kernel's chained operations (mm).
GEOMETRIC_E_MM: Final = 0.011
# Perimeter (head circumference) accuracy (mm).
PERIMETER_MM: Final = 0.032
# File fidelity: a written file's vertices vs the in-app geometry (mm; FR-102, ALG-06).
FILE_FIDELITY_MM: Final = 1e-4

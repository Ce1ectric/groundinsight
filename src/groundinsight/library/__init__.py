# groundinsight/library/__init__.py
"""
The standard library of types: common cables and typical earth electrodes.

A network is quicker to draw from types that already exist. The library
holds three kinds:

* branch types of common cables, built from data-sheet values with the
  formulas of the documentation page "Types from data sheets"
  (:mod:`~groundinsight.library.cables`): 20 kV single-core cable systems in
  trefoil (aluminium and copper) and four-core LV cables with PEN;
* branch types of overhead lines, built from conductor tables and typical
  line geometries (:mod:`~groundinsight.library.overhead_lines`): 10 and
  20 kV lines without an earth wire, whose ends no earthing conductor joins,
  low-voltage lines with a PEN and 110 to 380 kV lines with an earth wire;
* bus types of typical earth electrodes, precomputed with groundfield
  (:mod:`~groundinsight.library.electrodes`).

Every type is an ordinary :class:`~groundinsight.BranchType` or
:class:`~groundinsight.BusType`: copy it into a network as it is, or change a
copy (``model_copy(update=...)``) for another formation or soil. The builders
:func:`cable_system_type`, :func:`lv_cable_type` and
:func:`overhead_line_type` make a type of a cable or line the library does
not list from the rows of a data sheet; :func:`design_branch_type` makes one
from a few accessible values -- materials, cross-sections, the formation and
its distances -- and says what it estimated
(:mod:`~groundinsight.library.designer`).
"""

from .cables import (
    LV_CABLES,
    MV_CABLES,
    LvCableData,
    MvCableData,
    cable_system_type,
    lv_cable_type,
    standard_branch_types,
)
from .designer import (
    BranchTypeDesign,
    CableDesign,
    OverheadLineDesign,
    branch_design_options,
    design_branch_type,
)
from .electrodes import standard_bus_types
from .overhead_lines import (
    CONDUCTORS,
    LINE_GEOMETRIES,
    OVERHEAD_LINES,
    LineGeometry,
    OverheadConductorData,
    OverheadLineData,
    overhead_line_type,
)

__all__ = [
    "BranchTypeDesign",
    "CONDUCTORS",
    "CableDesign",
    "LINE_GEOMETRIES",
    "LV_CABLES",
    "LineGeometry",
    "LvCableData",
    "MV_CABLES",
    "MvCableData",
    "OVERHEAD_LINES",
    "OverheadConductorData",
    "OverheadLineData",
    "OverheadLineDesign",
    "branch_design_options",
    "cable_system_type",
    "design_branch_type",
    "lv_cable_type",
    "overhead_line_type",
    "standard_branch_types",
    "standard_bus_types",
]

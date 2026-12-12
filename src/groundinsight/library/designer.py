# groundinsight/library/designer.py
r"""
Branch types from a few accessible values: the type designer.

The builders :func:`~groundinsight.cable_system_type` and
:func:`~groundinsight.overhead_line_type` need the rows of a data sheet or of
a conductor table. The designer asks for what a planner knows without one --
*cable or overhead line*, materials, cross-sections, the laying and its
distances -- looks up or estimates the rest, says what it estimated, and
writes the same formulas:

* the loop of a conductor with earth return in Carson's closed form,
  $E(r) = \pi^2 10^{-4} f + j\,4\pi 10^{-4} f \ln(D_E/r)$ per km with the
  equivalent depth $D_E = 658\sqrt{\rho/f}$ m, the form IEC 60909-3 and
  Oeding and Oswald use for the earth return of lines and cables;
* the reduction factor of an earthing conductor bonded at both ends,
  $r = \lvert 1 - Z_m'/Z_s'\rvert$.

**Cables** (:class:`CableDesign`).

* Three **single-core cables**, screens bonded at both ends: the three
  screens are one conductor of the radius
  $\mathrm{GMR}_b = (r_S\,d_m^2)^{1/3}$ with the mean screen radius $r_S$ and
  the geometric mean axis distance $d_m$ -- the axis distance $d$ in
  **trefoil**, $\sqrt[3]{2}\,d$ in a **flat** formation (distances $d$, $d$,
  $2d$). Then $Z_s' = R_S'/3 + E(\mathrm{GMR}_b)$ and
  $Z_m' = E(\mathrm{GMR}_b)$. In trefoil this is the exact reduction of the
  three screens; in a flat formation the screens do not share the current
  equally and the faulted core matters, so the formula is the mean over the
  three cores. :attr:`BranchTypeDesign.figures` reports the exact reduction
  next to it (``r_exact_mean``, ``r_exact_max``).
* A **three-core cable with a common screen** or sheath: the cores lie inside
  the screen, so $Z_s' = R_S' + E(r_S)$ and $Z_m' = E(r_S)$.
* A screen **bonded at one end** carries no fault current: the type has no
  earthing conductor, as an overhead line without an earth wire.

Resistances are the values of EN 60228 for copper and aluminium conductors of
the tabulated cross-sections, otherwise resistivity over cross-section (IEC
60287-1-1: copper 17.241, aluminium 28.264, lead 214 Ohm mm²/km), at the
temperature of the design ($\alpha_{20}$ 0.00393, 0.00403 and 0.004 per K).
Where the diameters of the data sheet are not given they are estimated from
the cross-section and the voltage level: a compacted round conductor of 90 %
fill, the nominal XLPE insulation of 10, 20 and 30 kV cables (3.4, 5.5 and
8.0 mm), and 9 mm for everything outside the insulation. These lengths enter
through a logarithm only; over the 20 kV cables of the standard library the
estimate moves the reduction factor by less than half a per cent. The operating
capacitance, where not given, is that of the coaxial insulation with
$\varepsilon_r = 2.4$.

**Overhead lines** (:class:`OverheadLineDesign`): conductors of
:data:`~groundinsight.library.CONDUCTORS` by designation and the typical
geometry of the voltage level
(:data:`~groundinsight.library.LINE_GEOMETRIES`), every distance of which can
be replaced. Two earth wires are one conductor of half the resistance and the
radius $\sqrt{\mathrm{GMR}\,d_{QQ}}$, as in IEC 60909-3; the distance to the
phases is then the geometric mean of all six distances. The type itself is
written by :func:`~groundinsight.overhead_line_type`.
"""

import logging
import math
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

from ..models.core_models import BranchType
from ..utils.impedance_calculator import compute_impedance
from .cables import BEDDING_MM, SCREEN_WIRE_MM, SEMICON_MM
from .earth_return import earth_value, loop_term
from .overhead_lines import (
    CONDUCTORS,
    LINE_GEOMETRIES,
    LineGeometry,
    OverheadConductorData,
    OverheadLineData,
    overhead_line_type,
)

logger = logging.getLogger(__name__)

__all__ = [
    "BranchTypeDesign",
    "CableDesign",
    "OverheadLineDesign",
    "branch_design_options",
    "design_branch_type",
]

#: Resistance of class 2 conductors at 20 °C, Ohm/km, by cross-section in mm² (EN 60228).
EN_60228: Dict[str, Dict[float, float]] = {
    "Cu": {16.0: 1.15, 25.0: 0.727, 35.0: 0.524, 50.0: 0.387, 70.0: 0.268, 95.0: 0.193, 120.0: 0.153,
           150.0: 0.124, 185.0: 0.0991, 240.0: 0.0754, 300.0: 0.0601, 400.0: 0.0470, 500.0: 0.0366,
           630.0: 0.0283, 800.0: 0.0221, 1000.0: 0.0176},
    "Al": {16.0: 1.91, 25.0: 1.20, 35.0: 0.868, 50.0: 0.641, 70.0: 0.443, 95.0: 0.320, 120.0: 0.253,
           150.0: 0.206, 185.0: 0.164, 240.0: 0.125, 300.0: 0.100, 400.0: 0.0778, 500.0: 0.0605,
           630.0: 0.0469, 800.0: 0.0367, 1000.0: 0.0291},
}
#: Resistivity at 20 °C in Ohm mm²/km and temperature coefficient per K (IEC 60287-1-1).
RESISTIVITY: Dict[str, Tuple[float, float]] = {"Cu": (17.241, 0.00393), "Al": (28.264, 0.00403),
                                               "Pb": (214.0, 0.004)}
#: Nominal thickness of the XLPE insulation in mm by voltage level in kV.
XLPE_INSULATION_MM: Dict[float, float] = {10.0: 3.4, 20.0: 5.5, 30.0: 8.0}
#: Fill factor of a compacted round stranded conductor.
CONDUCTOR_FILL = 0.9
#: Outer diameter less the diameter over the insulation, mm: semi-conducting layer, bedding,
#: screen, tapes and a sheath of 2.5 mm on either side.
OUTER_BUILD_UP_MM = 9.0
#: Relative permittivity of XLPE for the estimated capacitance.
XLPE_PERMITTIVITY = 2.4
#: ``2 pi epsilon_0`` in nF/km.
TWO_PI_EPSILON_0 = 2 * math.pi * 8.8541878128e-12 * 1e12

CONSTRUCTIONS = ("single-core", "three-core")
FORMATIONS = ("trefoil", "flat")
BONDINGS = ("both-ends", "single-point")
#: Screen materials of a design; the thermal check of a type knows the first two.
SCREEN_MATERIALS = ("Cu", "Al", "Pb")


@dataclass(frozen=True)
class CableDesign:
    """
    A cable system described by a few accessible values.

    Attributes
    ----------
    conductor_material : {"Al", "Cu"}
        Material of the phase conductors.
    conductor_cross_section_mm2 : float
        Cross-section of one phase conductor, mm².
    screen_material : {"Cu", "Al", "Pb"}
        Material of the screen or sheath.
    screen_cross_section_mm2 : float
        Cross-section of one screen (of the common screen of a three-core
        cable), mm².
    voltage_level : float
        Nominal voltage in kV.
    construction : {"single-core", "three-core"}
        Three single-core cables, each with its screen, or one three-core
        cable with a common screen.
    formation : {"trefoil", "flat"}
        Laying of the three single-core cables.
    axial_spacing_mm : float, optional
        Axis distance of neighbouring cables, mm; default the outer diameter
        (touching cables).
    bonding : {"both-ends", "single-point"}
        Screens bonded to the earthing systems at both ends, or at one end
        only.
    temperature_C : float
        Temperature of conductors and screens, °C.
    conductor_resistance : float, optional
        Resistance of a phase conductor at 20 °C, Ohm/km; default EN 60228.
    screen_resistance : float, optional
        Resistance of one screen at 20 °C, Ohm/km; default EN 60228 or
        resistivity over cross-section.
    diameter_over_insulation_mm : float, optional
        Diameter over the insulation of a single-core cable, mm; estimated
        where not given.
    insulation_thickness_mm : float, optional
        Thickness of the insulation, mm; default the nominal value of the
        voltage level.
    outer_diameter_mm : float, optional
        Outer diameter of a single-core cable, mm; estimated where not given.
    screen_diameter_mm : float, optional
        Mean diameter of the screen, mm. Needed for a three-core cable; for a
        single-core cable it replaces the value computed from the diameter
        over the insulation.
    capacitance_nf_per_km : float, optional
        Operating capacitance of a conductor to its screen, nF/km; estimated
        for single-core cables where not given.

    Examples
    --------
    >>> from groundinsight.library import CableDesign, design_branch_type
    >>> design = CableDesign(conductor_material="Cu", conductor_cross_section_mm2=240.0,
    ...                      screen_cross_section_mm2=25.0, voltage_level=10.0, formation="flat")
    >>> design_branch_type(design).branch_type.name
    '3 x 1x240 Cu / 25 Cu, 10 kV cable, flat'
    """

    conductor_material: str = "Al"
    conductor_cross_section_mm2: float = 150.0
    screen_material: str = "Cu"
    screen_cross_section_mm2: float = 25.0
    voltage_level: float = 20.0
    construction: str = "single-core"
    formation: str = "trefoil"
    axial_spacing_mm: Optional[float] = None
    bonding: str = "both-ends"
    temperature_C: float = 20.0
    conductor_resistance: Optional[float] = None
    screen_resistance: Optional[float] = None
    diameter_over_insulation_mm: Optional[float] = None
    insulation_thickness_mm: Optional[float] = None
    outer_diameter_mm: Optional[float] = None
    screen_diameter_mm: Optional[float] = None
    capacitance_nf_per_km: Optional[float] = None


@dataclass(frozen=True)
class OverheadLineDesign:
    """
    One circuit of an overhead line described by a few accessible values.

    Attributes
    ----------
    conductor : str
        Designation of the phase conductor in
        :data:`~groundinsight.library.CONDUCTORS`.
    voltage_level : float
        Nominal voltage in kV. A level of
        :data:`~groundinsight.library.LINE_GEOMETRIES` brings its typical
        distances.
    earthing_conductor : str, optional
        Designation of the earth wire or the PEN; ``None`` for a line without
        one.
    earth_wires : int
        Number of earth wires, 1 or 2.
    earth_wire_spacing_m : float, optional
        Distance of the two earth wires, m.
    phase_distance_m : float, optional
        Geometric mean distance of the phase conductors, m; default the
        typical value of the voltage level.
    earthing_conductor_distance_m : float, optional
        Geometric mean distance of the phase conductors to the earth wire,
        the earth wires or the PEN, m; default the typical value.
    mean_height_m : float, optional
        Mean height of the phase conductors above ground, m, for the
        capacitance to earth of a line without earth wire; default the
        typical value.
    bundle : int
        Number of sub-conductors per phase.
    bundle_spacing_m : float
        Distance of neighbouring sub-conductors, m.

    Examples
    --------
    >>> from groundinsight.library import OverheadLineDesign, design_branch_type
    >>> design = OverheadLineDesign(conductor="243-AL1/39-ST1A", voltage_level=110.0,
    ...                             earthing_conductor="St 50", earthing_conductor_distance_m=9.0)
    >>> design_branch_type(design).branch_type.name
    '243-AL1/39-ST1A 110 kV overhead line, earth wire St 50, d = 4.1 m, d_E = 9 m'
    """

    conductor: str = "94-AL1/15-ST1A"
    voltage_level: float = 20.0
    earthing_conductor: Optional[str] = None
    earth_wires: int = 1
    earth_wire_spacing_m: Optional[float] = None
    phase_distance_m: Optional[float] = None
    earthing_conductor_distance_m: Optional[float] = None
    mean_height_m: Optional[float] = None
    bundle: int = 1
    bundle_spacing_m: float = 0.4


@dataclass(frozen=True)
class BranchTypeDesign:
    """
    A designed branch type with the figures and the assumptions behind it.

    Attributes
    ----------
    branch_type : BranchType
        The type, ready for a network.
    figures : dict of str to float
        Per-km values at ``rho`` and ``f``: ``Z_self_re``, ``Z_self_im``,
        ``Z_mutual_re``, ``Z_mutual_im``, ``Z_phase_re``, ``Z_phase_im`` in
        Ohm/km (the self impedance is absent without an earthing conductor)
        and the reduction factor ``r`` (1 without an earthing conductor). A
        cable adds ``R_conductor_Ohm_per_km``, ``R_earthing_Ohm_per_km``,
        ``GMR_earthing_m`` and, for single-core cables bonded at both ends,
        the exact reduction of the three screens: ``r_exact_mean`` over the
        three cores and ``r_exact_max`` for the least favourable core.
    assumptions : list of str
        What was looked up or estimated, one sentence each.

    Examples
    --------
    >>> from groundinsight.library import BranchTypeDesign, CableDesign, design_branch_type
    >>> result = design_branch_type(CableDesign())
    >>> isinstance(result, BranchTypeDesign), result.branch_type.grounding_conductor
    (True, True)
    >>> result.assumptions[2]
    'Insulation thickness estimated: 5.5 mm, the nominal XLPE insulation of a 20 kV cable.'
    """

    branch_type: BranchType
    figures: Dict[str, float] = field(default_factory=dict)
    assumptions: List[str] = field(default_factory=list)


def _require(condition: bool, name: str, value: Any, expected: str) -> None:
    """Raise a ``ValueError`` that names the field, its value and what is expected."""
    if not condition:
        raise ValueError(f"{name} = {value!r}: {expected}.")


def _positive(name: str, value: Optional[float]) -> None:
    """A given number must be positive and finite."""
    if value is not None:
        _require(isinstance(value, (int, float)) and math.isfinite(value) and value > 0, name, value,
                 "must be a positive number")


def _resistance(material: str, area: float, given: Optional[float], temperature: float, what: str,
                field_name: str, notes: List[str], *, table_only: bool = False) -> float:
    """Resistance in Ohm/km at ``temperature``: given, from EN 60228 or from the resistivity."""
    resistivity, alpha = RESISTIVITY[material]
    if given is not None:
        base = float(given)
    elif area in EN_60228.get(material, {}):
        base = EN_60228[material][area]
        notes.append(f"Resistance of the {what} at 20 °C from EN 60228: {base:g} Ohm/km.")
    else:
        _require(not table_only, field_name, None,
                 f"EN 60228 has no {material} conductor of {area:g} mm², state the resistance in Ohm/km")
        base = float(f"{resistivity / area:.5g}")
        notes.append(f"Resistance of the {what} at 20 °C from the resistivity of {material}, "
                     f"{resistivity:g} Ohm mm²/km: {base:g} Ohm/km.")
    if temperature == 20.0:
        return base
    return round(base * (1 + alpha * (temperature - 20.0)), 6)


def _check_cable(design: CableDesign) -> None:
    """Refuse values outside the ranges, naming the field."""
    _require(design.conductor_material in EN_60228, "conductor_material", design.conductor_material,
             f"must be one of {sorted(EN_60228)}")
    _require(design.screen_material in SCREEN_MATERIALS, "screen_material", design.screen_material,
             f"must be one of {list(SCREEN_MATERIALS)}")
    _require(design.construction in CONSTRUCTIONS, "construction", design.construction,
             f"must be one of {list(CONSTRUCTIONS)}")
    _require(design.formation in FORMATIONS, "formation", design.formation, f"must be one of {list(FORMATIONS)}")
    _require(design.bonding in BONDINGS, "bonding", design.bonding, f"must be one of {list(BONDINGS)}")
    _require(-50.0 <= design.temperature_C <= 250.0, "temperature_C", design.temperature_C,
             "must lie between -50 and 250 °C")
    for name in ("conductor_cross_section_mm2", "screen_cross_section_mm2", "voltage_level"):
        _require(getattr(design, name) is not None, name, None, "must be a positive number")
    for name in ("conductor_cross_section_mm2", "screen_cross_section_mm2", "voltage_level", "axial_spacing_mm",
                 "conductor_resistance", "screen_resistance", "diameter_over_insulation_mm",
                 "insulation_thickness_mm", "outer_diameter_mm", "screen_diameter_mm", "capacitance_nf_per_km"):
        _positive(name, getattr(design, name))


def _insulation(design: CableDesign, notes: List[str]) -> float:
    """Thickness of the insulation in mm: given, or the nominal value of the voltage level."""
    if design.insulation_thickness_mm is not None:
        return design.insulation_thickness_mm
    _require(design.voltage_level in XLPE_INSULATION_MM, "diameter_over_insulation_mm", None,
             f"a {design.voltage_level:g} kV cable has no typical build-up here, state "
             "diameter_over_insulation_mm or insulation_thickness_mm (typical values exist for "
             f"{sorted(XLPE_INSULATION_MM)} kV)")
    thickness = XLPE_INSULATION_MM[design.voltage_level]
    notes.append(f"Insulation thickness estimated: {thickness:g} mm, the nominal XLPE insulation of a "
                 f"{design.voltage_level:g} kV cable.")
    return thickness


def _single_core_geometry(design: CableDesign, notes: List[str]) -> Tuple[float, float, float, float]:
    """Conductor radius, radius over the insulation, mean screen radius and outer diameter, mm."""
    over_insulation = design.diameter_over_insulation_mm
    if over_insulation is None:
        thickness = _insulation(design, notes)
        conductor = math.sqrt(4 * design.conductor_cross_section_mm2 / (math.pi * CONDUCTOR_FILL))
        over_insulation = round(conductor + 2 * (thickness + SEMICON_MM), 1)
        notes.append(f"Diameter over the insulation estimated: {over_insulation:g} mm (compacted round "
                     f"conductor of {conductor:.1f} mm).")
        r_conductor = conductor / 2
    else:
        r_conductor = over_insulation / 2 - _insulation(design, notes) - SEMICON_MM
        _require(r_conductor > 0, "insulation_thickness_mm", design.insulation_thickness_mm,
                 "leaves no conductor inside the diameter over the insulation")
    if design.screen_diameter_mm is not None:
        r_screen = design.screen_diameter_mm / 2
    else:
        r_screen = over_insulation / 2 + SEMICON_MM + BEDDING_MM + SCREEN_WIRE_MM / 2
    outer = design.outer_diameter_mm
    if outer is None:
        outer = round(over_insulation + OUTER_BUILD_UP_MM, 1)
        notes.append(f"Outer diameter estimated: {outer:g} mm.")
    _require(outer > 2 * r_screen, "outer_diameter_mm", outer, "must exceed the diameter of the screen")
    return r_conductor, over_insulation / 2, r_screen, outer


def _capacitance(design: CableDesign, r_conductor: float, r_insulation: float, notes: List[str]) -> Optional[float]:
    """Operating capacitance in nF/km: given, or that of the coaxial insulation."""
    if design.capacitance_nf_per_km is not None:
        return design.capacitance_nf_per_km
    inner = r_conductor + SEMICON_MM
    value = round(TWO_PI_EPSILON_0 * XLPE_PERMITTIVITY / math.log(r_insulation / inner), -1)
    notes.append(f"Capacitance estimated: {value:g} nF/km, coaxial XLPE insulation with a relative "
                 f"permittivity of {XLPE_PERMITTIVITY:g}.")
    return value


def _screen_matrix(r_screen_m: float, axis_m: float, formation: str, resistance: float,
                   rho: float, f: float) -> Tuple[np.ndarray, np.ndarray]:
    """Impedance matrix of the three screens and their couplings to the three cores, Ohm/km."""
    far = 2 * axis_m if formation == "flat" else axis_m
    distances = np.array([[r_screen_m, axis_m, far], [axis_m, r_screen_m, axis_m], [far, axis_m, r_screen_m]])
    coupling = np.vectorize(lambda distance: earth_value(float(distance), rho, f))(distances)
    return coupling + np.eye(3) * resistance, coupling


def _exact_screens(r_screen_m: float, axis_m: float, formation: str, resistance: float,
                   rho: float, f: float) -> Tuple[List[float], float]:
    """
    Exact reduction of three bonded screens.

    Returns the reduction factor for a fault in each core and the largest
    share of one screen in the current of the three (the screens ideally
    bonded, the coupling alone driving them).
    """
    z_ss, coupling = _screen_matrix(r_screen_m, axis_m, formation, resistance, rho, f)
    weights = np.linalg.solve(z_ss, np.ones(3))
    factors = [float(abs(1 - weights @ coupling[:, core])) for core in range(3)]
    shares = []
    for core in range(3):
        currents = -np.linalg.solve(z_ss, coupling[:, core])
        shares.append(float(np.max(np.abs(currents)) / abs(currents.sum())))
    return factors, max(shares)


def _cable_name(design: CableDesign) -> str:
    """The default name of a designed cable type."""
    screen = f"{design.screen_cross_section_mm2:g} {design.screen_material}"
    conductor = f"{design.conductor_cross_section_mm2:g} {design.conductor_material}"
    if design.construction == "three-core":
        name = f"3x{conductor} / {screen}, {design.voltage_level:g} kV cable, common screen"
    else:
        name = f"3 x 1x{conductor} / {screen}, {design.voltage_level:g} kV cable, {design.formation}"
        if design.axial_spacing_mm is not None:
            name += f" at {design.axial_spacing_mm:g} mm"
    if design.bonding == "single-point":
        name += ", screen bonded at one end"
    if design.temperature_C != 20.0:
        name += f", {design.temperature_C:g} °C"
    return name


def _cable_description(design: CableDesign, notes: List[str]) -> str:
    """What the type is and what it rests on, for the description of the type."""
    if design.construction == "three-core":
        laying = "three-core cable with a common screen"
    else:
        spacing = "touching" if design.axial_spacing_mm is None else f"axis distance {design.axial_spacing_mm:g} mm"
        laying = f"three single-core cables, {design.formation}, {spacing}"
    bonding = "screens bonded at both ends" if design.bonding == "both-ends" else (
        "screen bonded at one end: no earthing conductor joins the stations")
    text = (f"Type designer: {laying}, {bonding}, {design.temperature_C:g} °C. Conductor "
            f"{design.conductor_cross_section_mm2:g} mm² {design.conductor_material}, screen "
            f"{design.screen_cross_section_mm2:g} mm² {design.screen_material}.")
    return " ".join([text, *notes])


def _thermal(design: CableDesign, share: float) -> Dict[str, Any]:
    """Material and cross-section of the earthing conductor for the thermal check."""
    if design.screen_material not in ("Cu", "Al"):
        return {}
    return {"conductor_material": design.screen_material,
            "cross_section_mm2": round(design.screen_cross_section_mm2 / share, 1)}


def _design_cable(design: CableDesign, name: str, rho: float, f: float) -> BranchTypeDesign:
    """The branch type of a cable design."""
    _check_cable(design)
    notes: List[str] = []
    r_conductor_ohm = _resistance(design.conductor_material, design.conductor_cross_section_mm2,
                                  design.conductor_resistance, design.temperature_C, "conductor",
                                  "conductor_resistance", notes, table_only=True)
    r_screen_ohm = _resistance(design.screen_material, design.screen_cross_section_mm2, design.screen_resistance,
                               design.temperature_C, "screen", "screen_resistance", notes)
    figures = {"R_conductor_Ohm_per_km": r_conductor_ohm, "R_earthing_Ohm_per_km": r_screen_ohm}
    capacitance = design.capacitance_nf_per_km
    share = 1.0
    if design.construction == "three-core":
        _require(design.screen_diameter_mm is not None, "screen_diameter_mm", None,
                 "a three-core cable needs the mean diameter of its common screen in mm")
        gmr_earthing = round(design.screen_diameter_mm / 2 * 1e-3, 8)
        gmr_core = round(math.exp(-0.25) * math.sqrt(design.conductor_cross_section_mm2 / math.pi) * 1e-3, 8)
        notes.append("Phase conductors taken as round conductors of the same cross-section.")
        screen_term = repr(r_screen_ohm)
    else:
        r_conductor, r_insulation, r_screen, outer = _single_core_geometry(design, notes)
        axis_mm = design.axial_spacing_mm if design.axial_spacing_mm is not None else outer
        _require(axis_mm >= outer, "axial_spacing_mm", axis_mm,
                 f"is smaller than the outer diameter of {outer:g} mm, the cables would overlap")
        axis = axis_mm * 1e-3
        mean = axis * (2 ** (1 / 3) if design.formation == "flat" else 1.0)
        gmr_earthing = round((r_screen * 1e-3 * mean**2) ** (1 / 3), 8)
        gmr_core = round(math.exp(-0.25) * r_conductor * 1e-3, 8)
        screen_term = f"{r_screen_ohm!r}/3"
        capacitance = _capacitance(design, r_conductor, r_insulation, notes)
        if design.bonding == "both-ends":
            factors, share = _exact_screens(round(r_screen * 1e-3, 8), axis, design.formation, r_screen_ohm, rho, f)
            figures.update(r_exact_mean=float(np.mean(factors)), r_exact_max=max(factors))
            share = _exact_screens(round(r_screen * 1e-3, 8), axis, design.formation, r_screen_ohm, 100.0, 50.0)[1]
    figures["GMR_earthing_m"] = gmr_earthing
    z_pp = loop_term(repr(r_conductor_ohm), gmr_core)
    common = dict(name=name or _cable_name(design), description=_cable_description(design, notes),
                  c_shield_nf_per_km=capacitance, voltage_level=float(design.voltage_level))
    if design.bonding == "single-point":
        figures.pop("GMR_earthing_m")
        branch_type = BranchType(grounding_conductor=False, self_impedance_formula="nan",
                                 mutual_impedance_formula="0*l", phase_impedance_formula=f"{z_pp}*l", **common)
    else:
        z_s, z_m = loop_term(screen_term, gmr_earthing), loop_term("", gmr_earthing)
        branch_type = BranchType(grounding_conductor=True, self_impedance_formula=f"{z_s}*l",
                                 mutual_impedance_formula=f"{z_m}*l",
                                 phase_impedance_formula=f"({z_pp} - {z_m}**2/{z_s})*l",
                                 **_thermal(design, share), **common)
    return BranchTypeDesign(branch_type, figures, notes)


def _check_line(design: OverheadLineDesign) -> None:
    """Refuse values outside the ranges, naming the field."""
    _require(design.conductor in CONDUCTORS, "conductor", design.conductor,
             f"is not a conductor of the library, which has {list(CONDUCTORS)}")
    _require(design.earthing_conductor is None or design.earthing_conductor in CONDUCTORS, "earthing_conductor",
             design.earthing_conductor, f"is not a conductor of the library, which has {list(CONDUCTORS)}")
    _require(isinstance(design.bundle, int) and design.bundle >= 1, "bundle", design.bundle,
             "must be a whole number of at least 1")
    _require(design.earth_wires in (1, 2), "earth_wires", design.earth_wires, "must be 1 or 2")
    for name in ("voltage_level", "bundle_spacing_m"):
        _require(getattr(design, name) is not None, name, None, "must be a positive number")
    for name in ("voltage_level", "phase_distance_m", "earthing_conductor_distance_m", "mean_height_m",
                 "earth_wire_spacing_m", "bundle_spacing_m"):
        _positive(name, getattr(design, name))


def _line_geometry(design: OverheadLineDesign, notes: List[str]) -> LineGeometry:
    """The typical geometry of the voltage level with the given distances in place."""
    typical = LINE_GEOMETRIES.get(float(design.voltage_level))
    given = {name: getattr(design, name)
             for name in ("phase_distance_m", "earthing_conductor_distance_m", "mean_height_m")
             if getattr(design, name) is not None}
    if typical is None:
        _require("phase_distance_m" in given, "phase_distance_m", None,
                 f"a {design.voltage_level:g} kV line has no typical geometry here, state the mean distance of "
                 f"the phase conductors in m (typical geometries exist for {sorted(LINE_GEOMETRIES)} kV)")
        return LineGeometry(float(design.voltage_level), source="distances as stated", **given)
    if not given:
        return typical
    stated = ", ".join(f"{name} = {value:g} m" for name, value in given.items())
    notes.append(f"Stated distances replace the typical geometry: {stated}.")
    return replace(typical, source=f"{typical.source}; stated: {stated}", **given)


def _earth_wire(design: OverheadLineDesign, notes: List[str]) -> Optional[OverheadConductorData]:
    """The earthing conductor of the line; two earth wires as one equivalent conductor."""
    if design.earthing_conductor is None:
        return None
    wire = CONDUCTORS[design.earthing_conductor]
    if design.earth_wires == 1:
        return wire
    _require(design.earth_wire_spacing_m is not None, "earth_wire_spacing_m", None,
             "two earth wires need their distance in m")
    single = math.exp(-wire.relative_permeability / 4) * wire.diameter_mm / 2 * 1e-3
    radius = math.sqrt(single * design.earth_wire_spacing_m)
    notes.append(f"Two earth wires at {design.earth_wire_spacing_m:g} m as one conductor of half the resistance "
                 f"and the radius sqrt(GMR d) = {radius:.4g} m; the distance to the phase conductors is the "
                 "geometric mean of all six distances.")
    area = None if wire.cross_section_mm2 is None else 2 * wire.cross_section_mm2
    return OverheadConductorData(f"2 x {wire.designation}", round(wire.conductor_resistance / 2, 6),
                                 2e3 * radius, wire.source, wire.material, area, 0.0)


def _design_line(design: OverheadLineDesign, name: str) -> BranchTypeDesign:
    """The branch type of an overhead-line design."""
    _check_line(design)
    notes: List[str] = []
    geometry = _line_geometry(design, notes)
    wire = _earth_wire(design, notes)
    if wire is not None:
        _require(geometry.earthing_conductor_distance_m is not None, "earthing_conductor_distance_m", None,
                 f"a {geometry.voltage_level:g} kV line has no typical distance to an earthing conductor, state "
                 "the mean distance of the phase conductors to it in m")
    line = OverheadLineData(CONDUCTORS[design.conductor], geometry, wire, design.bundle, design.bundle_spacing_m)
    branch_type = overhead_line_type(line)
    typical = LINE_GEOMETRIES.get(float(design.voltage_level))
    if name:
        branch_type = branch_type.model_copy(update={"name": name})
    elif geometry is not typical:
        distances = [f"d = {geometry.phase_distance_m:g} m"]
        if wire is not None:
            distances.append(f"d_E = {geometry.earthing_conductor_distance_m:g} m")
        branch_type = branch_type.model_copy(update={"name": f"{branch_type.name}, {', '.join(distances)}"})
    return BranchTypeDesign(branch_type, {}, notes)


def _figures(branch_type: BranchType, rho: float, f: float) -> Dict[str, float]:
    """Per-km impedances of the type and its reduction factor at ``rho`` and ``f``."""
    def value(formula: str) -> complex:
        number = compute_impedance(formula, [f], {"rho": rho, "l": 1.0})[f]
        return complex(number.real, number.imag)

    figures = {"rho": rho, "f": f}
    z_m = value(branch_type.mutual_impedance_formula)
    z_p = value(branch_type.phase_impedance_formula)
    figures.update(Z_mutual_re=z_m.real, Z_mutual_im=z_m.imag, Z_phase_re=z_p.real, Z_phase_im=z_p.imag)
    if not branch_type.grounding_conductor:
        figures["r"] = 1.0
        return figures
    z_s = value(branch_type.self_impedance_formula)
    figures.update(Z_self_re=z_s.real, Z_self_im=z_s.imag, r=abs(1 - z_m / z_s))
    return figures


def design_branch_type(design: Union[CableDesign, OverheadLineDesign], *, name: str = "", rho: float = 100.0,
                       frequency: float = 50.0) -> BranchTypeDesign:
    """
    The branch type of a cable or an overhead line from a few accessible values.

    See the module docstring for the formulas and the estimates.

    Parameters
    ----------
    design : CableDesign or OverheadLineDesign
        The description of the cable system or of the line.
    name : str, optional
        Name of the type; default a name that states the design.
    rho : float, optional
        Specific earth resistance in Ohm*m the figures are computed for.
    frequency : float, optional
        Frequency in Hz the figures are computed for.

    Returns
    -------
    BranchTypeDesign
        The type, its per-km figures at ``rho`` and ``frequency``, and the
        assumptions made.

    Raises
    ------
    TypeError
        If ``design`` is neither a :class:`CableDesign` nor an
        :class:`OverheadLineDesign`.
    ValueError
        If a value of the design is out of range or missing; the message
        names the field.

    Examples
    --------
    >>> from groundinsight.library import CableDesign, OverheadLineDesign, design_branch_type
    >>> cable = design_branch_type(CableDesign(conductor_material="Al", conductor_cross_section_mm2=150.0,
    ...                                        screen_cross_section_mm2=25.0, voltage_level=20.0))
    >>> cable.branch_type.name, round(cable.figures["r"], 3)
    ('3 x 1x150 Al / 25 Cu, 20 kV cable, trefoil', 0.337)
    >>> flat = design_branch_type(CableDesign(formation="flat", axial_spacing_mm=200.0))
    >>> round(flat.figures["r"], 3), round(flat.figures["r_exact_max"], 3)
    (0.376, 0.377)
    >>> line = design_branch_type(OverheadLineDesign(conductor="243-AL1/39-ST1A", voltage_level=110.0,
    ...                                              earthing_conductor="St 50"))
    >>> line.branch_type.name
    '243-AL1/39-ST1A 110 kV overhead line, earth wire St 50'
    """
    _require(isinstance(rho, (int, float)) and rho > 0, "rho", rho, "must be a positive number")
    _require(isinstance(frequency, (int, float)) and frequency > 0, "frequency", frequency,
             "must be a positive number")
    if isinstance(design, CableDesign):
        result = _design_cable(design, name, float(rho), float(frequency))
    elif isinstance(design, OverheadLineDesign):
        result = _design_line(design, name)
    else:
        raise TypeError(f"design must be a CableDesign or an OverheadLineDesign, not {type(design).__name__}.")
    figures = {**result.figures, **_figures(result.branch_type, float(rho), float(frequency))}
    return BranchTypeDesign(result.branch_type, figures, result.assumptions)


def branch_design_options() -> Dict[str, Any]:
    """
    The choices a form for a :class:`CableDesign` or an :class:`OverheadLineDesign` offers.

    Returns
    -------
    dict
        ``conductor_materials``, ``conductor_cross_sections_mm2``,
        ``screen_materials``, ``screen_cross_sections_mm2``,
        ``cable_voltage_levels`` (those with an estimated build-up),
        ``constructions``, ``formations`` and ``bondings`` of cables;
        ``line_conductors``, ``line_voltage_levels`` and ``line_geometries``
        (by voltage level: ``phase_distance_m``,
        ``earthing_conductor_distance_m``, ``mean_height_m`` and what the
        earthing conductor is called, ``"earth wire"`` or ``"PEN"``) of
        overhead lines.

    Examples
    --------
    >>> from groundinsight.library import branch_design_options
    >>> options = branch_design_options()
    >>> options["formations"], options["cable_voltage_levels"]
    (['trefoil', 'flat'], [10.0, 20.0, 30.0])
    """
    areas = sorted(EN_60228["Al"])
    return {
        "conductor_materials": sorted(EN_60228),
        "conductor_cross_sections_mm2": areas,
        "screen_materials": list(SCREEN_MATERIALS),
        "screen_cross_sections_mm2": areas,
        "cable_voltage_levels": sorted(XLPE_INSULATION_MM),
        "constructions": list(CONSTRUCTIONS),
        "formations": list(FORMATIONS),
        "bondings": list(BONDINGS),
        "line_conductors": list(CONDUCTORS),
        "line_voltage_levels": sorted(LINE_GEOMETRIES),
        "line_geometries": {
            level: {"phase_distance_m": geometry.phase_distance_m,
                    "earthing_conductor_distance_m": geometry.earthing_conductor_distance_m,
                    "mean_height_m": geometry.mean_height_m,
                    "earthing_conductor": geometry.earthing_conductor}
            for level, geometry in LINE_GEOMETRIES.items()},
    }

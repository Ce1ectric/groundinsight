# groundinsight/library/overhead_lines.py
r"""
Branch types of overhead lines, built from conductor tables and typical line geometries.

What an overhead line does in an earth fault depends on whether a conductor
joins the earthing systems of its two ends. :func:`overhead_line_type`
builds both kinds, with the earth-return term $E(r)$ of
:mod:`~groundinsight.library.earth_return`:

* **Without an earth wire** (the medium-voltage lines on poles, 10 and
  20 kV): nothing returns a part of the fault current to the source and
  nothing joins the earth electrodes. The whole current that reaches the
  faulted station through the phase conductor enters the soil through the
  electrodes there, and the reduction factor of the line is 1. The type has
  ``grounding_conductor=False``, the open end ``"nan"`` as self impedance --
  it says "no earthing conductor" also to a copy on which the flag is
  switched on, where the loop of the phase conductor would turn the copy
  into an earth wire of the phase conductor's cross-section -- and
  ``"0*l"`` as coupling. What remains is the loop of one phase conductor
  with earth return, $Z_{pp}' = R' + E(\mathrm{GMR})$, as phase impedance,
  and the capacitance to earth.
* **With an earth wire** (110 kV and above) **or a PEN** (the fourth
  conductor of a low-voltage line): this conductor is the earthing conductor
  of the branch, as the screen is that of a cable. A span is a branch and a
  tower a bus with its footing as electrode.

For the earthing conductor $Q$ of resistance $R_Q'$ and radius $r_Q$, at the
geometric mean distance $d_{QL}$ from the three phase conductors -- so the
type does not depend on which phase is faulted --

$$
Z_s' = R_Q' + E\!\left(r_Q\,e^{-\mu_r/4}\right), \qquad
Z_m' = E(d_{QL}), \qquad
Z_\mathrm{red}' = Z_{pp}' - \frac{Z_m'^2}{Z_s'} .
$$

A **bundle** of $n$ sub-conductors on a circle of radius $r_T$ is one
conductor of the radius $r_B = \sqrt[n]{n\,r\,r_T^{\,n-1}}$, the geometric
mean radius $r_B\,e^{-1/(4n)}$ and the resistance $R'/n$.

**Conductors.** Resistance at 20 °C and diameter are the values of EN 50182
(:data:`CONDUCTORS`); Oeding and Oswald, Table 9.2, and the pandapower
standard types give the same resistances. The aluminium cross-section is
that of Table 9.2 or, for the conductors it does not list, that of the
aluminium wires. The geometric mean radius of a phase conductor is that
of a solid round conductor, $e^{-1/4} r$. As an earthing conductor, a steel
rope and an aluminium-steel conductor with a single layer of aluminium carry
their current around a magnetic core: their inner inductance is that of
$\mu_r \approx 25$ and $\mu_r \approx 5$ (Oeding and Oswald, eq. 9.50); the
resistance of the steel rope is its alternating-current value, 1.5 times the
direct-current one. Both hold at 50 Hz and for the currents of an earth
fault; a steel earth wire is not described well at harmonics.

**Geometry.** A conductor table does not give the line. The mean distances
are those of typical lines (:data:`LINE_GEOMETRIES`) and enter through
logarithms:

* 110, 220 and 380 kV: single circuit on a Donau tower with one earth wire,
  the dimensions of Oeding and Oswald, Table 9.7. With them the zero-sequence
  impedances of that table are reproduced within 0.002 Ohm/km; only its row
  with the steel earth wire is computed with the direct-current resistance.
* 20 kV: mean height 5 m and phase distance 1.6 m, the example of Oeding and
  Oswald for the capacitances of a 20 kV line without earth wire.
* 10 kV: phase distance 1.0 m, for which the positive-sequence reactance
  $\omega\mu_0/(2\pi)\,\ln(d/\mathrm{GMR})$ of every conductor agrees with
  the pandapower standard type within 0.6 %; mean height 5 m as at 20 kV.
* 0.4 kV: 0.5 m between any two of the four conductors, the lower end of
  the range of Oeding and Oswald, appendix A.12; the reactance then agrees
  with the pandapower standard types within 3 %.

**Capacitance to earth** of a line without earth wire
(``c_earth_nf_per_km``): what a neutral-point element charges in an earth
fault; its current comes out of the soil along the line, in the node model
from remote earth (:mod:`groundinsight.supply`). With the three conductors
at the same potential, each of radius $r$ at the mean height $h$ and the
geometric mean distance $d$ from the other two (Oeding and Oswald, eq. 9.96),

$$
C_E' = \frac{2\pi\varepsilon_0}
            {\ln\!\left(\dfrac{2h}{r}\,\dfrac{4h^2 + d^2}{d^2}\right)} ,
$$

the mean over a transposed line: $2h$ is the distance of a conductor to its
own image, $\sqrt{4h^2 + d^2}$ that to the images of the other two. This is
the zero-sequence capacitance, about half the operating capacitance of a line
table; the two are not interchangeable. The lines with an earth wire carry no
capacitance: its division between earth wire and earth needs the mean heights
of phase conductors and earth wire, which the table of the geometries does
not give. A low-voltage line gets none either: a TN system is solidly
earthed.

Resistances are the 20 °C values, as for the cables.
"""

import logging
import math
from dataclasses import dataclass
from typing import Dict, List, Optional

from ..models.core_models import BranchType
from .earth_return import loop_term

logger = logging.getLogger(__name__)

__all__ = [
    "CONDUCTORS",
    "LINE_GEOMETRIES",
    "OVERHEAD_LINES",
    "LineGeometry",
    "OverheadConductorData",
    "OverheadLineData",
    "overhead_line_type",
]

#: ``2 pi epsilon_0`` in nF/km.
TWO_PI_EPSILON_0 = 2 * math.pi * 8.8541878128e-12 * 1e12


@dataclass(frozen=True)
class OverheadConductorData:
    """
    Table values of a bare conductor of an overhead line.

    Attributes
    ----------
    designation : str
        Designation of the conductor, e.g. ``"94-AL1/15-ST1A"``.
    conductor_resistance : float
        Resistance at 20 °C, Ohm/km: the DC value of the table; for a steel
        rope the value at 50 Hz.
    diameter_mm : float
        Diameter of the complete conductor, mm.
    source : str
        Where the values come from.
    material : {"Al", "Steel", "Cu"}
        Material that carries the current, for the thermal check of the
        conductor as an earthing conductor.
    cross_section_mm2 : float, optional
        Cross-section of that material, mm² (of an aluminium-steel conductor
        the aluminium).
    relative_permeability : float
        Relative permeability for the inner inductance of the conductor **as
        an earthing conductor**: 1 for two or more layers of aluminium, about
        5 for a single layer on a steel core, about 25 for a steel rope.
    """

    designation: str
    conductor_resistance: float
    diameter_mm: float
    source: str
    material: str = "Al"
    cross_section_mm2: Optional[float] = None
    relative_permeability: float = 1.0


@dataclass(frozen=True)
class LineGeometry:
    """
    Mean distances of a typical overhead line of one voltage level.

    Attributes
    ----------
    voltage_level : float
        Nominal voltage in kV.
    phase_distance_m : float
        Geometric mean distance of the three phase conductors (bundle
        centres), m.
    source : str
        Where the distances come from.
    mean_height_m : float, optional
        Mean height of the phase conductors above ground, m: the height at
        the tower less 0.7 times the sag. Needed for the capacitance to earth
        of a line without earth wire.
    earthing_conductor_distance_m : float, optional
        Geometric mean distance of the three phase conductors to the earth
        wire or the PEN, m. Needed for a line with one.
    earthing_conductor : str
        What the earthing conductor of such a line is called in the name of
        the type: ``"earth wire"`` or ``"PEN"``.
    """

    voltage_level: float
    phase_distance_m: float
    source: str
    mean_height_m: Optional[float] = None
    earthing_conductor_distance_m: Optional[float] = None
    earthing_conductor: str = "earth wire"


@dataclass(frozen=True)
class OverheadLineData:
    """
    One circuit of an overhead line: conductors and geometry.

    Attributes
    ----------
    conductor : OverheadConductorData
        The phase conductor, or the sub-conductor of a bundle.
    geometry : LineGeometry
        The mean distances of the line.
    earthing_conductor : OverheadConductorData, optional
        The earth wire or the PEN; ``None`` for a line without one.
    bundle : int
        Number of sub-conductors per phase.
    bundle_spacing_m : float
        Distance of neighbouring sub-conductors, m.
    """

    conductor: OverheadConductorData
    geometry: LineGeometry
    earthing_conductor: Optional[OverheadConductorData] = None
    bundle: int = 1
    bundle_spacing_m: float = 0.4


_EN_50182 = ('EN 50182:2001, conductors AL1/ST1A, as tabulated by Lumino Industries ("EN 50182 : 2001 - Type '
             'A1/ST1A")')
_OEDING_STEEL = ("Oeding and Oswald, Table 9.7, note 1: radius 1.15 sqrt(50 mm² / pi), resistance 1.5 x "
                 "0.15 Ohm mm²/m / 50 mm² at 50 Hz, relative permeability 25")
_OEDING = "D. Oeding, B. R. Oswald, Elektrische Kraftwerke und Netze, 8th ed., Springer Vieweg, 2016"


def _acsr(designation: str, resistance: float, diameter: float, aluminium: float,
          permeability: float = 1.0) -> OverheadConductorData:
    """One aluminium-steel conductor of EN 50182 (``permeability`` 5 for a single layer of aluminium)."""
    return OverheadConductorData(designation, resistance, diameter, _EN_50182, "Al", aluminium, permeability)


#: The conductors of the standard library, by designation.
CONDUCTORS: Dict[str, OverheadConductorData] = {row.designation: row for row in [
    _acsr("15-AL1/3-ST1A", 1.8769, 5.40, 15.3, 5.0),
    _acsr("24-AL1/4-ST1A", 1.2012, 6.75, 23.9, 5.0),
    _acsr("34-AL1/6-ST1A", 0.8342, 8.10, 34.4, 5.0),
    _acsr("48-AL1/8-ST1A", 0.5939, 9.60, 48.3, 5.0),
    _acsr("70-AL1/11-ST1A", 0.4132, 11.70, 69.9),
    _acsr("94-AL1/15-ST1A", 0.3060, 13.60, 94.4),
    _acsr("122-AL1/20-ST1A", 0.2376, 15.50, 121.6),
    _acsr("149-AL1/24-ST1A", 0.1940, 17.10, 148.9),
    _acsr("184-AL1/30-ST1A", 0.1571, 19.00, 183.8),
    _acsr("243-AL1/39-ST1A", 0.1188, 21.80, 243.0),
    # Earth wires of Oeding and Oswald, Table 9.7: a single layer of aluminium, and a steel rope.
    _acsr("44-AL1/32-ST1A", 0.6574, 11.20, 44.0, 5.0),
    OverheadConductorData("St 50", 4.5, 9.18, _OEDING_STEEL, "Steel", 50.0, 25.0),
]}

#: Typical lines by voltage level in kV (see the module docstring for the sources).
LINE_GEOMETRIES: Dict[float, LineGeometry] = {geometry.voltage_level: geometry for geometry in [
    LineGeometry(0.4, 0.5, f"{_OEDING}, appendix A.12 (0.5 to 1.0 m); distance to the PEN taken as that "
                           "of the phases (estimate)",
                 earthing_conductor_distance_m=0.5, earthing_conductor="PEN"),
    LineGeometry(10.0, 1.0, "phase distance from the reactance of the pandapower standard types at 10 kV; "
                            f"mean height as at 20 kV ({_OEDING}, section 9.5.3)", mean_height_m=5.0),
    LineGeometry(20.0, 1.6, f"{_OEDING}, section 9.5.3, example of a 20 kV line without earth wire",
                 mean_height_m=5.0),
    LineGeometry(110.0, 4.1, f"{_OEDING}, Table 9.7, Donau tower with one earth wire",
                 earthing_conductor_distance_m=10.8),
    LineGeometry(220.0, 6.2, f"{_OEDING}, Table 9.7, Donau tower with one earth wire",
                 earthing_conductor_distance_m=16.3),
    LineGeometry(380.0, 8.4, f"{_OEDING}, Table 9.7, Donau tower with one earth wire",
                 earthing_conductor_distance_m=24.0),
]}


def _line(level: float, conductor: str, earthing: str = "", bundle: int = 1) -> OverheadLineData:
    """One line of the library, from the designations of its conductors."""
    return OverheadLineData(CONDUCTORS[conductor], LINE_GEOMETRIES[level], CONDUCTORS.get(earthing), bundle)


_LV = ("15-AL1/3-ST1A", "24-AL1/4-ST1A", "48-AL1/8-ST1A", "94-AL1/15-ST1A")
_MV_10 = ("34-AL1/6-ST1A", "48-AL1/8-ST1A", "70-AL1/11-ST1A", "94-AL1/15-ST1A", "122-AL1/20-ST1A", "149-AL1/24-ST1A")
_MV_20 = (*_MV_10, "184-AL1/30-ST1A", "243-AL1/39-ST1A")
_HV = "243-AL1/39-ST1A"

#: The overhead lines of the standard library: low voltage with a PEN of the phase conductor's
#: kind, 10 and 20 kV without an earth wire, and the single circuits of Oeding and Oswald,
#: Table 9.7, with an earth wire.
OVERHEAD_LINES: List[OverheadLineData] = [
    *[_line(0.4, conductor, conductor) for conductor in _LV],
    *[_line(10.0, conductor) for conductor in _MV_10],
    *[_line(20.0, conductor) for conductor in _MV_20],
    *[_line(110.0, _HV, wire) for wire in ("St 50", "44-AL1/32-ST1A", _HV)],
    *[_line(220.0, _HV, wire) for wire in ("44-AL1/32-ST1A", _HV)],
    _line(220.0, _HV, _HV, bundle=2),
    _line(380.0, _HV, _HV, bundle=4),
]


def _phase_loop(line: OverheadLineData) -> str:
    """The loop ``(R/n + E(GMR))`` of one phase conductor or bundle with earth return, per km."""
    radius = line.conductor.diameter_mm / 2 * 1e-3
    count = line.bundle
    if count > 1:
        circle = line.bundle_spacing_m / (2 * math.sin(math.pi / count))
        radius = (count * radius * circle ** (count - 1)) ** (1 / count)
    gmr = round(math.exp(-0.25 / count) * radius, 8)  # solid round conductors (estimate)
    resistance = repr(line.conductor.conductor_resistance)
    return loop_term(resistance if count == 1 else f"{resistance}/{count}", gmr)


def _earth_capacitance(line: OverheadLineData) -> Optional[float]:
    """Capacitance of one conductor to earth in nF/km, the three at the same potential."""
    height, distance = line.geometry.mean_height_m, line.geometry.phase_distance_m
    if height is None or line.earthing_conductor is not None:
        return None
    radius = line.conductor.diameter_mm / 2 * 1e-3
    images = (4 * height**2 + distance**2) / distance**2
    return round(TWO_PI_EPSILON_0 / math.log(2 * height / radius * images), 2)


def _name(line: OverheadLineData) -> str:
    """The name of the type: conductors, voltage level, earthing conductor."""
    conductors = line.conductor.designation if line.bundle == 1 else f"{line.bundle}x{line.conductor.designation}"
    wire = line.earthing_conductor
    if wire is None:
        earthing = "no earth wire"
    elif line.geometry.earthing_conductor == "earth wire":
        earthing = f"earth wire {wire.designation}"
    else:
        earthing = line.geometry.earthing_conductor
    return f"{conductors} {line.geometry.voltage_level:g} kV overhead line, {earthing}"


def _sources(line: OverheadLineData) -> str:
    """The sources of conductors and geometry, each once."""
    sources = [line.conductor.source]
    if line.earthing_conductor is not None and line.earthing_conductor.source not in sources:
        sources.append(line.earthing_conductor.source)
    return f"Source: {'; '.join(sources)}. Geometry: {line.geometry.source}."


def overhead_line_type(line: OverheadLineData, *, name: str = "") -> BranchType:
    r"""
    The branch type of one circuit of a three-phase overhead line.

    Without an earth wire no earthing conductor joins the buses: the fault
    current the line carries enters the soil through the electrodes at the
    fault, and the reduction factor of the line is 1. With an earth wire or
    a PEN that conductor is the earthing conductor of the branch. See the
    module docstring for the formulas and the geometries; 20 °C.

    Parameters
    ----------
    line : OverheadLineData
        Conductors and geometry of the circuit.
    name : str, optional
        Name of the type; default the conductors, the voltage level and the
        earthing conductor, e.g. ``"94-AL1/15-ST1A 20 kV overhead line, no
        earth wire"``.

    Returns
    -------
    BranchType
        Without an earthing conductor: ``grounding_conductor=False`` with an
        open self impedance (``"nan"``), no coupling, the loop of a phase
        conductor with earth return as phase impedance, and the capacitance
        to earth ``c_earth_nf_per_km`` where the geometry has a mean height.
        With one: ``grounding_conductor=True`` with self, mutual and reduced
        phase impedance, and material and cross-section of the earthing
        conductor for the thermal check. Always the ``voltage_level``.

    Raises
    ------
    ValueError
        If the line has an earthing conductor and its geometry no distance
        to it.

    Examples
    --------
    >>> from groundinsight.library import CONDUCTORS, LINE_GEOMETRIES, OverheadLineData, overhead_line_type
    >>> line = overhead_line_type(OverheadLineData(CONDUCTORS["94-AL1/15-ST1A"], LINE_GEOMETRIES[20.0]))
    >>> line.name, line.grounding_conductor, line.c_earth_nf_per_km
    ('94-AL1/15-ST1A 20 kV overhead line, no earth wire', False, 5.06)
    >>> with_earth_wire = overhead_line_type(OverheadLineData(
    ...     CONDUCTORS["243-AL1/39-ST1A"], LINE_GEOMETRIES[110.0], CONDUCTORS["St 50"]))
    >>> with_earth_wire.name, with_earth_wire.grounding_conductor
    ('243-AL1/39-ST1A 110 kV overhead line, earth wire St 50', True)
    """
    geometry, wire = line.geometry, line.earthing_conductor
    conductors = f"3 x {line.conductor.designation}" if line.bundle == 1 else (
        f"3 x {line.bundle} x {line.conductor.designation} (bundles, {line.bundle_spacing_m:g} m)")
    z_pp = _phase_loop(line)
    if wire is None:
        capacitance = _earth_capacitance(line)
        estimate = "" if capacitance is None else (
            f" Capacitance to earth for a mean height of {geometry.mean_height_m:g} m and a mean phase "
            f"distance of {geometry.phase_distance_m:g} m.")
        return BranchType(
            name=name or _name(line),
            description=(f"Three-phase overhead line, {conductors}, no earth wire, 20 °C: no earthing conductor "
                         f"joins the stations.{estimate} {_sources(line)}"),
            grounding_conductor=False,
            self_impedance_formula="nan",
            mutual_impedance_formula="0*l",
            phase_impedance_formula=f"{z_pp}*l",
            c_earth_nf_per_km=capacitance,
            voltage_level=geometry.voltage_level,
        )
    if geometry.earthing_conductor_distance_m is None:
        raise ValueError(
            f"The geometry of the {geometry.voltage_level:g} kV line has no distance to an earthing conductor "
            f"(earthing_conductor_distance_m), which a line with {wire.designation} as "
            f"{geometry.earthing_conductor} needs.")
    radius = wire.diameter_mm / 2 * 1e-3
    # six significant digits: the equivalent radius of a steel rope is a few micrometres
    gmr = float(f"{math.exp(-wire.relative_permeability / 4) * radius:.6g}")
    z_s = loop_term(repr(wire.conductor_resistance), gmr)
    z_m = loop_term("", geometry.earthing_conductor_distance_m)
    return BranchType(
        name=name or _name(line),
        description=(f"Three-phase overhead line, {conductors}, {geometry.earthing_conductor} {wire.designation} "
                     f"as earthing conductor at a mean distance of {geometry.earthing_conductor_distance_m:g} m, "
                     f"20 °C. {_sources(line)}"),
        grounding_conductor=True,
        self_impedance_formula=f"{z_s}*l",
        mutual_impedance_formula=f"{z_m}*l",
        phase_impedance_formula=f"({z_pp} - {z_m}**2/{z_s})*l",
        conductor_material=wire.material,
        cross_section_mm2=wire.cross_section_mm2,
        voltage_level=geometry.voltage_level,
    )

# tests/test_standard_library.py
"""
The standard library of types (``groundinsight.library``), each number a second way.

* MV cable systems: the type of NA2XS(F)2Y 1x300RM/25 is the type the
  documentation page derives (``docs/snippets/types_from_datasheets.py``);
  for every row the bundle formula equals the matrix reduction of the three
  screens (``bundle_equivalent`` of the page), and a one-branch network
  solved with ``run_fault`` gives ``r = |1 - Z_m/Z_s|``.
* LV cables: the coupling over the geometric mean distance is the mean of
  the three phase-PEN couplings; the phase formula is ``Z_s - Z_m²/Z_s``.
* Overhead lines without an earth wire (10 and 20 kV): no earthing conductor
  joins the stations (the whole fault current enters the soil at the fault,
  r = 1); the phase loop against the documentation page's closed form and
  Carson's integral; the capacitance to earth against the potential
  coefficients of two arrangements and against the worked example of Oeding
  and Oswald; the geometries against the reactance and the operating
  capacitance of the pandapower standard types.
* Overhead lines with an earth wire (110 to 380 kV): the positive- and
  zero-sequence impedances of Oeding and Oswald, Table 9.7, from the
  formulas of the types; the reduction factor and the loop of the earth wire
  against the numbers of their section 16.4.
* Low-voltage lines with a PEN: the loops by the documentation page's closed
  form.
* Electrode presets: the rods against Dwight's closed form, every preset
  proportional to rho in homogeneous soil, the stored formula against its
  table.
"""

import cmath
import dataclasses
import math
import pathlib
import sys
import warnings

import numpy as np
import pytest

import groundinsight as gi
from groundinsight.library import (
    CONDUCTORS,
    LINE_GEOMETRIES,
    LV_CABLES,
    MV_CABLES,
    OVERHEAD_LINES,
    OverheadLineData,
    cable_system_type,
    lv_cable_type,
    overhead_line_type,
)
from groundinsight.library.cables import BEDDING_MM, SCREEN_WIRE_MM, SEMICON_MM

sys.path.insert(0, str(pathlib.Path(gi.__file__).resolve().parents[2] / "docs" / "snippets"))
import types_from_datasheets as page  # noqa: E402 -- the documentation page's own derivation


_FIELD = {"self_impedance_formula": "self_impedance", "mutual_impedance_formula": "mutual_impedance",
          "phase_impedance_formula": "phase_impedance"}


def _per_km(cable, formula, rho, f):
    """A formula of ``cable`` as the library evaluates it: a 1 km branch in a network."""
    station = gi.BusType(name="station", system_type="Substation", voltage_level=20.0, impedance_formula="1.0")
    net = gi.create_network(name="km", frequencies=[f])
    for bus in ("A", "B"):
        gi.create_bus(name=bus, type=station, network=net)
    branch = gi.create_branch(name="K", type=cable, from_bus="A", to_bus="B", length=1.0,
                              specific_earth_resistance=rho, network=net)
    return complex(getattr(branch, _FIELD[formula])[f])


def test_the_300_system_is_the_type_of_the_documentation_page():
    cable = gi.standard_branch_types()["NA2XS(F)2Y 1x300RM/25 12/20 kV"]
    reference = page.cable_system
    assert (cable.self_impedance_formula, cable.mutual_impedance_formula, cable.phase_impedance_formula,
            cable.cross_section_mm2) == (reference.self_impedance_formula, reference.mutual_impedance_formula,
                                         reference.phase_impedance_formula, reference.cross_section_mm2)


@pytest.mark.parametrize("row", MV_CABLES, ids=lambda r: r.designation)
@pytest.mark.parametrize("rho, f", [(100.0, 50.0), (100.0, 250.0), (1000.0, 50.0)])
def test_every_mv_system_is_the_matrix_reduction_of_its_three_screens(row, rho, f):
    cable = cable_system_type(row)
    r_screen = round((row.diameter_over_insulation_mm / 2 + SEMICON_MM + BEDDING_MM + SCREEN_WIRE_MM / 2) * 1e-3, 8)
    d = row.outer_diameter_mm * 1e-3
    trefoil = [(0.0, 0.0), (d, 0.0), (d / 2, d * math.sqrt(3) / 2)]
    z_s, z_m = page.bundle_equivalent(trefoil, 0, r_screen, row.screen_resistance, rho, f)
    assert _per_km(cable, "self_impedance_formula", rho, f) == pytest.approx(z_s, rel=1e-6)
    assert _per_km(cable, "mutual_impedance_formula", rho, f) == pytest.approx(z_m, rel=1e-6)
    # Thermal cross-section: the screen over the faulted core's share (page method, 100 Ohm*m, 50 Hz).
    share = page.screen_current_shares(trefoil, 0, r_screen, row.screen_resistance, 100.0, 50.0)[0]
    assert cable.cross_section_mm2 == round(row.screen_cross_section_mm2 / share, 1)


CABLE_NAMES = [row.designation for row in [*MV_CABLES, *LV_CABLES]]
#: The overhead lines without an earthing conductor (10 and 20 kV), and those with one.
OPEN_LINES = [row for row in OVERHEAD_LINES if row.earthing_conductor is None]
WIRED_LINES = [row for row in OVERHEAD_LINES if row.earthing_conductor is not None]
LINE_NAMES = [
    *[f"{c}-ST1A 0.4 kV overhead line, PEN" for c in ("15-AL1/3", "24-AL1/4", "48-AL1/8", "94-AL1/15")],
    *[f"{c}-ST1A 10 kV overhead line, no earth wire"
      for c in ("34-AL1/6", "48-AL1/8", "70-AL1/11", "94-AL1/15", "122-AL1/20", "149-AL1/24")],
    *[f"{c}-ST1A 20 kV overhead line, no earth wire"
      for c in ("34-AL1/6", "48-AL1/8", "70-AL1/11", "94-AL1/15", "122-AL1/20", "149-AL1/24", "184-AL1/30", "243-AL1/39")],
    "243-AL1/39-ST1A 110 kV overhead line, earth wire St 50",
    "243-AL1/39-ST1A 110 kV overhead line, earth wire 44-AL1/32-ST1A",
    "243-AL1/39-ST1A 110 kV overhead line, earth wire 243-AL1/39-ST1A",
    "243-AL1/39-ST1A 220 kV overhead line, earth wire 44-AL1/32-ST1A",
    "243-AL1/39-ST1A 220 kV overhead line, earth wire 243-AL1/39-ST1A",
    "2x243-AL1/39-ST1A 220 kV overhead line, earth wire 243-AL1/39-ST1A",
    "4x243-AL1/39-ST1A 380 kV overhead line, earth wire 243-AL1/39-ST1A",
]
OPEN_NAMES = [name for name in LINE_NAMES if name.endswith("no earth wire")]
LINE_20 = "94-AL1/15-ST1A 20 kV overhead line, no earth wire"


def _row_id(row):
    return overhead_line_type(row).name


@pytest.mark.parametrize("name", CABLE_NAMES + [name for name in LINE_NAMES if name not in OPEN_NAMES])
def test_a_network_reproduces_the_reduction_factor_of_every_cable(name):
    cable = gi.standard_branch_types()[name]
    station = gi.BusType(name="station", system_type="Substation", voltage_level=20.0, impedance_formula="2.0")
    net = gi.create_network(name="one", frequencies=[50.0, 250.0])
    for bus in ("A", "B"):
        gi.create_bus(name=bus, type=station, specific_earth_resistance=100.0, network=net)
    gi.create_branch(name="K", type=cable, from_bus="A", to_bus="B", length=1.0, specific_earth_resistance=100.0,
                     network=net)
    gi.create_source(name="I", bus="A", values={50.0: 1000.0, 250.0: 100.0}, network=net)
    gi.create_fault(name="F", bus="B", scalings={50.0: 1.0, 250.0: 1.0}, network=net)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a standard type raises no warning in a plain network
        result = gi.run_fault(net, "F")
    for f in (50.0, 250.0):
        z_s, z_m = (_per_km(cable, "self_impedance_formula", 100.0, f), _per_km(cable, "mutual_impedance_formula", 100.0, f))
        # One cable from a source earthed with Z_A = 2 Ohm: r = (Z_s - Z_m) / (Z_s + Z_A).
        assert result.reduction_factor.value[f] == pytest.approx(abs((z_s - z_m) / (z_s + 2.0)), rel=1e-9)


@pytest.mark.parametrize("row", LV_CABLES, ids=lambda r: r.designation)
def test_an_lv_cable_couples_over_the_mean_of_its_three_phase_pen_distances(row):
    """Second way: the mean of the three loop impedances phase-earthing conductor, distance by distance.

    Four cores sit on a square (two neighbours at d, one across at sqrt(2) d);
    five on a regular pentagon in the order PE, N, L1, L2, L3 (one phase next
    to the protective conductor, two at the diagonal, the golden ratio times
    d). A reduced PEN has its own radius, resistance and insulation.
    """
    cable = lv_cable_type(row)
    r = math.sqrt(row.cross_section_mm2 / math.pi) * 1e-3
    pen_area = row.pen_cross_section_mm2 or row.cross_section_mm2
    pen_resistance = row.pen_resistance or row.conductor_resistance
    r_pen = math.sqrt(pen_area / math.pi) * 1e-3
    d = r + r_pen + (row.insulation_thickness_mm + (row.pen_insulation_thickness_mm or row.insulation_thickness_mm)) * 1e-3
    diagonal = 2 * math.cos(math.pi / 5)       # of a regular pentagon with side 1: the golden ratio
    distances = (d, d, math.sqrt(2) * d) if row.cores == 4 else (d, diagonal * d, diagonal * d)
    for f in (50.0, 250.0):
        mean = sum(page.loop_impedance(0.0, x, 100.0, f) for x in distances) / 3
        assert _per_km(cable, "mutual_impedance_formula", 100.0, f) == pytest.approx(mean, rel=1e-6)
        z_s = _per_km(cable, "self_impedance_formula", 100.0, f)
        assert z_s == pytest.approx(page.loop_impedance(pen_resistance, math.exp(-0.25) * r_pen, 100.0, f), rel=1e-6)
        z_pp = page.loop_impedance(row.conductor_resistance, math.exp(-0.25) * r, 100.0, f)
        z_m = _per_km(cable, "mutual_impedance_formula", 100.0, f)
        assert _per_km(cable, "phase_impedance_formula", 100.0, f) == pytest.approx(z_pp - z_m**2 / z_s, rel=1e-6)
    assert (cable.conductor_material, cable.cross_section_mm2) == ("Al", pen_area)
    assert (cable.voltage_level, cable.c_shield_nf_per_km) == (0.4, None)


def test_the_capacitance_of_an_mv_cable_agrees_with_its_geometry():
    """Second way: the coaxial capacitor between conductor screen and insulation screen, XLPE."""
    for row in MV_CABLES:
        cable = cable_system_type(row)
        assert (cable.voltage_level, cable.c_shield_nf_per_km) == (20.0, row.capacitance_nf_per_km)
        outer = row.diameter_over_insulation_mm
        inner = outer - 2 * row.insulation_thickness_mm
        geometry = 2 * math.pi * 8.854e-12 * 2.4 / math.log(outer / inner) * 1e12   # nF/km
        assert row.capacitance_nf_per_km == pytest.approx(geometry, rel=0.06), row.designation


def test_the_existing_types_keep_their_formulas():
    """The sixteen types of the first library are the rows they were: results with them do not move."""
    import hashlib
    import json

    types = gi.standard_branch_types()
    first = [row.designation for row in MV_CABLES[:11]] + [row.designation for row in LV_CABLES[:5]]
    record = {name: [types[name].self_impedance_formula, types[name].mutual_impedance_formula,
                     types[name].phase_impedance_formula, types[name].cross_section_mm2] for name in first}
    assert hashlib.md5(json.dumps(record, sort_keys=True).encode()).hexdigest() == "97b2fba581b41b20ee046f270ad6d3de"


def test_the_library_names_are_unique_readable_and_cite_their_source():
    branch, bus = gi.standard_branch_types(), gi.standard_bus_types()
    assert len(branch) == len(MV_CABLES) + len(LV_CABLES) + len(OVERHEAD_LINES) == 91
    assert (len(MV_CABLES), len(LV_CABLES), len(OVERHEAD_LINES)) == (26, 40, 25)
    assert [overhead_line_type(row).name for row in OVERHEAD_LINES] == LINE_NAMES
    assert list(branch) == CABLE_NAMES + LINE_NAMES  # the cables first, in the order they had
    for t in [*branch.values(), *bus.values()]:
        assert "_" not in t.name
    for t in branch.values():
        assert "Source:" in t.description
    assert gi.standard_branch_types() is not gi.standard_branch_types()  # fresh, the caller may change it


# --- overhead lines ---------------------------------------------------------------------------------------


def _span(line, *, length=5.0, source=True):
    """Stations A and B (2 Ohm each) joined by ``line`` alone, fault at B."""
    station = gi.BusType(name="station", system_type="Substation", voltage_level=20.0, impedance_formula="2.0")
    net = gi.create_network(name="span", frequencies=[50.0, 250.0])
    for bus in ("A", "B"):
        gi.create_bus(name=bus, type=station, specific_earth_resistance=100.0, network=net)
    gi.create_branch(name="L", type=line, from_bus="A", to_bus="B", length=length, specific_earth_resistance=100.0,
                     network=net)
    if source:
        gi.create_source(name="I", bus="A", values={50.0: 1000.0, 250.0: 100.0}, network=net)
    gi.create_fault(name="F", bus="B", scalings={50.0: 1.0, 250.0: 1.0}, network=net)
    return net


def _epr(net, bus, f):
    rows = net.res_buses("F").filter(bus_name=bus, frequency_Hz=f)
    return rows["EPR_V"][0]


@pytest.mark.parametrize("name", OPEN_NAMES)
def test_an_overhead_line_without_earth_wire_returns_no_current(name):
    """Nothing joins the two electrodes: the whole current enters the soil at the fault and leaves it at
    the source, each over its own 2 Ohm, and the line carries no earth current."""
    line = gi.standard_branch_types()[name]
    assert (line.grounding_conductor, line.self_impedance_formula, line.mutual_impedance_formula) == (False, "nan", "0*l")
    assert (line.c_shield_nf_per_km, line.conductor_material, line.cross_section_mm2) == (None, None, None)
    assert f" {line.voltage_level:g} kV " in name
    net = _span(line)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a standard type raises no warning in a plain network
        assert gi.check_network(net) == []
        result = gi.run_fault(net, "F")
    assert result.diagnostics == []
    for f, current in ((50.0, 1000.0), (250.0, 100.0)):
        assert result.reduction_factor.value[f] == pytest.approx(1.0, rel=1e-12)
        assert _epr(net, "B", f) == pytest.approx(2.0 * current, rel=1e-12)
        assert _epr(net, "A", f) == pytest.approx(2.0 * current, rel=1e-12)
    assert net.res_branches("F")["I_branch_A"].to_list() == [0.0, 0.0, 0.0]


def test_a_copy_with_the_earthing_conductor_switched_on_is_still_open():
    """The open self impedance, not only the flag, says that there is no earthing conductor."""
    line = gi.standard_branch_types()[LINE_20].model_copy(update={"name": "copy", "grounding_conductor": True})
    net = _span(line)
    result = gi.run_fault(net, "F")
    assert result.reduction_factor.value[50.0] == pytest.approx(1.0, rel=1e-12)
    assert _epr(net, "B", 50.0) == pytest.approx(2000.0, rel=1e-12)


@pytest.mark.parametrize("row", OPEN_LINES, ids=_row_id)
def test_the_phase_loop_of_an_overhead_line_two_ways(row):
    """Second way: the closed form of the documentation page; third: Carson's integral at the mean height."""
    line = overhead_line_type(row)
    gmr = math.exp(-0.25) * row.conductor.diameter_mm / 2 * 1e-3
    height = row.geometry.mean_height_m
    for rho, f, tolerance in ((100.0, 50.0, 2e-3), (100.0, 250.0, 5e-3), (1000.0, 50.0, 2e-3)):
        value = _per_km(line, "phase_impedance_formula", rho, f)
        assert value == pytest.approx(page.loop_impedance(row.conductor.conductor_resistance, gmr, rho, f), rel=1e-6)
        carson = row.conductor.conductor_resistance + page.carson_earth_impedance(height, height, 0.0, gmr, rho, f)
        assert abs(value - carson) <= tolerance * abs(carson)


def _zero_sequence_capacitance(radius, positions):
    """Capacitance to earth per conductor in nF/km, all at the same potential: the potential
    coefficients of the conductors and their images, inverted."""
    count = len(positions)
    potential = np.empty((count, count))
    for i, (x_i, h_i) in enumerate(positions):
        for k, (x_k, h_k) in enumerate(positions):
            potential[i, k] = (math.log(2 * h_i / radius) if i == k
                               else math.log(math.hypot(x_i - x_k, h_i + h_k) / math.hypot(x_i - x_k, h_i - h_k)))
    capacitance = np.linalg.inv(potential / (2 * math.pi * 8.8541878128e-12))
    return capacitance.sum() / count * 1e12


@pytest.mark.parametrize("row", OPEN_LINES, ids=_row_id)
def test_the_capacitance_to_earth_of_an_overhead_line_agrees_with_its_potential_coefficients(row):
    """Second way: the matrix of potential coefficients of a flat and of a triangular arrangement with
    the mean phase distance of the type, instead of the closed form of the transposed line."""
    line = overhead_line_type(row)
    radius, h, d = row.conductor.diameter_mm / 2 * 1e-3, row.geometry.mean_height_m, row.geometry.phase_distance_m
    step = d / 2 ** (1 / 3)   # flat: distances step, step, 2 step have the geometric mean d
    flat = [(-step, h), (0.0, h), (step, h)]
    rise = d * math.sqrt(3) / 2   # equilateral triangle of side d, its centroid at the mean height
    triangle = [(-d / 2, h - rise / 3), (d / 2, h - rise / 3), (0.0, h + 2 * rise / 3)]
    assert line.c_earth_nf_per_km == pytest.approx(_zero_sequence_capacitance(radius, flat), rel=0.01)
    assert line.c_earth_nf_per_km == pytest.approx(_zero_sequence_capacitance(radius, triangle), rel=0.01)
    # Oeding and Oswald, Table 9.9: 4.3 ... 5.3 nF/km for lines below 30 kV.
    assert 4.3 <= line.c_earth_nf_per_km <= 5.3


def test_the_20_kv_line_is_the_worked_example_of_oeding_and_oswald():
    """Section 9.5.3: 20 kV, no earth wire, h = 5 m, d = 1.6 m, Al/St 50/8 with r = 4.8 mm gives
    C_1' = 9.58 nF/km and C_0' = 4.92 nF/km (with the image distance taken as 2 h), and a capacitive
    earth-fault current of 0.054 A/km (Table 9.9, note 1)."""
    line = gi.standard_branch_types()["48-AL1/8-ST1A 20 kV overhead line, no earth wire"]
    geometry = LINE_GEOMETRIES[20.0]
    assert (geometry.mean_height_m, geometry.phase_distance_m, CONDUCTORS["48-AL1/8-ST1A"].diameter_mm) == (5.0, 1.6, 9.6)
    two_pi_epsilon = 2 * math.pi * 8.854   # nF/km, the constant as printed
    approximate = two_pi_epsilon / (3 * math.log(2 * 5.0 / (0.0048 * 1.6**2) ** (1 / 3)))
    assert round(approximate, 2) == 4.92 and round(two_pi_epsilon / math.log(1.6 / 0.0048), 2) == 9.58
    assert line.c_earth_nf_per_km == pytest.approx(4.92, rel=0.003)   # the type keeps the exact image distance
    current = math.sqrt(3) * 2 * math.pi * 50.0 * line.c_earth_nf_per_km * 1e-9 * 20e3
    assert current == pytest.approx(0.054, abs=0.001)


#: Phase distance per voltage level against pandapower: tolerance of the reactance, of the operating capacitance.
PANDAPOWER_AGREEMENT = {0.4: (0.03, None), 10.0: (0.006, 0.05), 20.0: (0.03, 0.03)}


def test_the_line_geometries_agree_with_the_pandapower_standard_types():
    """The phase distance of a type is not from a conductor table. With it, reactance and operating
    capacitance of the line are those of the pandapower standard types of the same conductors."""
    pp = pytest.importorskip("pandapower")
    std = pp.available_std_types(pp.create_empty_network(), "line")
    checked = 0
    for row in OVERHEAD_LINES:
        level = row.geometry.voltage_level
        if level not in PANDAPOWER_AGREEMENT:
            continue
        reference = std.loc[f"{row.conductor.designation} {level}"]
        radius, d = row.conductor.diameter_mm / 2 * 1e-3, row.geometry.phase_distance_m
        assert row.conductor.conductor_resistance == reference["r_ohm_per_km"]
        reactance = 2 * math.pi * 50.0 * 2e-4 * math.log(d / (math.exp(-0.25) * radius))
        assert reactance == pytest.approx(reference["x_ohm_per_km"], rel=PANDAPOWER_AGREEMENT[level][0])
        if row.geometry.mean_height_m is not None:
            h = row.geometry.mean_height_m
            operating = 2 * math.pi * 8.8541878128 / math.log(d / radius * 2 * h / math.hypot(2 * h, d))
            assert operating == pytest.approx(reference["c_nf_per_km"], rel=PANDAPOWER_AGREEMENT[level][1])
            # The capacitance to earth is the smaller one: about half the operating capacitance.
            assert 0.40 < overhead_line_type(row).c_earth_nf_per_km / operating < 0.52
        checked += 1
    assert checked == 18


def test_the_charging_current_of_an_overhead_line_enters_at_the_fault_station():
    """Isolated neutral, 10 km of line: I_F = sqrt(3) omega C_E l U_n, all of it over the electrode of
    the faulted station (2 Ohm)."""
    line = gi.standard_branch_types()[LINE_20]
    net = _span(line, length=10.0, source=False)
    gi.create_isolated_neutral(name="N", bus="A", voltage_level=20.0, network=net)
    gi.run_fault(net, "F")
    current = math.sqrt(3) * 2 * math.pi * 50.0 * line.c_earth_nf_per_km * 1e-9 * 10.0 * 20e3
    assert current == pytest.approx(0.5507, rel=1e-3)
    row = net.res_fault("F").filter(frequency_Hz=50.0)
    assert row["I_F_A"][0] == pytest.approx(current, rel=1e-12)
    assert row["U_E_V"][0] == pytest.approx(2.0 * current, rel=1e-12)
    assert row["r"][0] == pytest.approx(1.0, rel=1e-12)


def test_a_ring_of_line_and_cable_is_the_coupled_solution_by_hand():
    """Line and cable in parallel between two stations. Second way: the screen loop and the equal voltage
    along the two phase conductors, two equations in the screen current and the cable's conductor current;
    the line has a phase loop and no screen equation."""
    line, cable = gi.standard_branch_types()[LINE_20], gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
    station = gi.BusType(name="station", system_type="Substation", voltage_level=20.0, impedance_formula="rho/12")
    net = gi.create_network(name="ring", frequencies=[50.0])
    for bus in ("A", "B"):
        gi.create_bus(name=bus, type=station, specific_earth_resistance=100.0, network=net)
    branches = {name: gi.create_branch(name=name, type=typ, from_bus="A", to_bus="B", length=5.0,
                                       specific_earth_resistance=100.0, network=net)
                for name, typ in (("line", line), ("cable", cable))}
    gi.create_source(name="I", bus="A", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus="B", scalings={50.0: 1.0}, network=net)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        gi.run_fault(net, "F")
    z_line = complex(branches["line"].phase_impedance[50.0])
    z_s, z_m = complex(branches["cable"].self_impedance[50.0]), complex(branches["cable"].mutual_impedance[50.0])
    z_cable = complex(branches["cable"].phase_impedance[50.0]) + z_m**2 / z_s   # the unreduced phase loop
    z_station = 100.0 / 12
    screen, conductor = np.linalg.solve(
        np.array([[z_s + 2 * z_station, z_m], [z_m, z_cable + z_line]]),
        np.array([-2 * z_station * 1000.0, z_line * 1000.0]))
    assert 0.5 < abs(conductor) / 1000.0 < 1.0 and abs(1000.0 - conductor) > 100.0   # both carry fault current
    assert _epr(net, "B", 50.0) == pytest.approx(abs(z_station * (1000.0 + screen)), rel=1e-9)
    currents = dict(zip(*net.res_branches("F").filter(frequency_Hz=50.0).select("branch_name", "I_branch_A"), strict=True))
    assert currents["cable"] == pytest.approx(abs(screen), rel=1e-9) and currents["line"] == 0.0


def test_an_overhead_line_type_survives_project_file_tables_and_database(tmp_path):
    line = gi.standard_branch_types()[OPEN_NAMES[0]]
    net = _span(line)
    gi.save_project(tmp_path / "span.json", net, None)
    assert gi.load_project(tmp_path / "span.json").network.branches["L"].type == line
    assert gi.network_from_tables(net.to_tables()).branches["L"].type == line
    database = gi.Database(str(tmp_path / "span.db"))
    try:
        database.save_network(net)
        loaded = database.load_network("span")
    finally:
        database.close()
    assert loaded.branches["L"].type == line
    assert math.isinf(loaded.branches["L"].self_impedance[50.0].real)


# --- overhead lines with an earth wire or a PEN -------------------------------------------------------------


def _bundle_gmr(row):
    """Geometric mean radius of a phase: the sub-conductors on their circle, each a solid round conductor."""
    radius, count = row.conductor.diameter_mm / 2 * 1e-3, row.bundle
    if count == 1:
        return math.exp(-0.25) * radius
    circle = row.bundle_spacing_m / (2 * math.sin(math.pi / count))
    # the count-th root of the product of all distances of one sub-conductor, itself with its own GMR
    distances = [2 * circle * math.sin(math.pi * k / count) for k in range(1, count)]
    return (math.exp(-0.25) * radius * math.prod(distances)) ** (1 / count)


@pytest.mark.parametrize("row", WIRED_LINES, ids=_row_id)
def test_a_line_with_an_earthing_conductor_has_the_loops_of_the_documentation_page(row):
    """Second way: every loop by the closed form of the documentation page; the bundle by the geometric
    mean of the distances between its sub-conductors instead of the equivalent radius."""
    line, wire, geometry = overhead_line_type(row), row.earthing_conductor, row.geometry
    wire_gmr = math.exp(-wire.relative_permeability / 4) * wire.diameter_mm / 2 * 1e-3
    for rho, f in ((100.0, 50.0), (500.0, 150.0)):
        z_s = page.loop_impedance(wire.conductor_resistance, wire_gmr, rho, f)
        z_m = page.loop_impedance(0.0, geometry.earthing_conductor_distance_m, rho, f)
        z_pp = page.loop_impedance(row.conductor.conductor_resistance / row.bundle, _bundle_gmr(row), rho, f)
        assert _per_km(line, "self_impedance_formula", rho, f) == pytest.approx(z_s, rel=1e-6)
        assert _per_km(line, "mutual_impedance_formula", rho, f) == pytest.approx(z_m, rel=1e-6)
        assert _per_km(line, "phase_impedance_formula", rho, f) == pytest.approx(z_pp - z_m**2 / z_s, rel=1e-6)
    assert line.grounding_conductor and (line.conductor_material, line.cross_section_mm2) == (
        wire.material, wire.cross_section_mm2)
    assert (line.voltage_level, line.c_earth_nf_per_km, line.c_shield_nf_per_km) == (geometry.voltage_level, None, None)


#: Oeding and Oswald, Table 9.7 (Donau tower, one earth wire, conductors Al/St 240/40, 100 Ohm*m), single
#: circuit: (level, earth wire, bundle) -> (Z_1', Z_0') in Ohm/km as printed.
TABLE_9_7 = {
    (110.0, "St 50", 1): (0.12 + 0.387j, 0.324 + 1.363j),
    (110.0, "44-AL1/32-ST1A", 1): (0.12 + 0.387j, 0.345 + 1.203j),
    (110.0, "243-AL1/39-ST1A", 1): (0.12 + 0.387j, 0.229 + 1.089j),
    (220.0, "44-AL1/32-ST1A", 1): (0.12 + 0.414j, 0.326 + 1.183j),
    (220.0, "243-AL1/39-ST1A", 1): (0.12 + 0.414j, 0.226 + 1.092j),
    (220.0, "243-AL1/39-ST1A", 2): (0.06 + 0.301j, 0.166 + 0.971j),
    (380.0, "243-AL1/39-ST1A", 4): (0.03 + 0.246j, 0.136 + 0.916j),
}


def _sequence_impedances(line, phase_distance):
    """Positive- and zero-sequence impedance per km from the three formulas of a type at 50 Hz, 100 Ohm*m.

    The loop of a phase is the reduced phase impedance with the earthing conductor's part put back;
    the coupling of two phases is the earth-return term at the phase distance:
    ``Z_1 = Z_pp - Z_g`` and ``Z_0 = Z_pp + 2 Z_g - 3 Z_m^2 / Z_s``.
    """
    z_s, z_m = (_per_km(line, "self_impedance_formula", 100.0, 50.0), _per_km(line, "mutual_impedance_formula", 100.0, 50.0))
    z_pp = _per_km(line, "phase_impedance_formula", 100.0, 50.0) + z_m**2 / z_s
    z_g = page.loop_impedance(0.0, phase_distance, 100.0, 50.0)
    return z_pp - z_g, z_pp + 2 * z_g - 3 * z_m**2 / z_s


@pytest.mark.parametrize("row", [row for row in WIRED_LINES if row.geometry.voltage_level >= 110.0], ids=_row_id)
def test_the_high_voltage_lines_reproduce_table_9_7_of_oeding_and_oswald(row):
    wire = row.earthing_conductor
    z_1_book, z_0_book = TABLE_9_7[(row.geometry.voltage_level, wire.designation, row.bundle)]
    z_1, z_0 = _sequence_impedances(overhead_line_type(row), row.geometry.phase_distance_m)
    assert abs(z_1.real - z_1_book.real) <= 0.002
    if (row.geometry.voltage_level, row.bundle) == (220.0, 2):
        # The printed reactance of the 220 kV bundle, 0.301 Ohm/km, does not follow from the distances of
        # its row (d = 6.2 m, a = 0.4 m give 0.293 with the table's own bundle radius of 6.62 cm, Table 9.3);
        # the zero-sequence impedance of the same row does, and the 380 kV bundle agrees in both.
        by_hand = 2 * math.pi * 50.0 * 2e-4 * (1 / 8 + math.log(6.2 / 0.0662))
        assert z_1.imag == pytest.approx(by_hand, abs=0.0005) and abs(z_1.imag - 0.293) <= 0.0005
    else:
        assert abs(z_1.imag - z_1_book.imag) <= 0.0015
    if wire.designation != "St 50":
        assert abs(z_0.real - z_0_book.real) <= 0.0025 and abs(z_0.imag - z_0_book.imag) <= 0.0015
        return
    # The row of the steel earth wire is printed for its direct-current resistance, 3.0 Ohm/km; the note
    # of the table and the type have the value at 50 Hz, 4.5 Ohm/km, with which r agrees with Bild 16.13.
    assert abs(z_0 - z_0_book) > 0.02
    direct = dataclasses.replace(row, earthing_conductor=dataclasses.replace(wire, conductor_resistance=3.0))
    z_0_direct = _sequence_impedances(overhead_line_type(direct), row.geometry.phase_distance_m)[1]
    assert abs(z_0_direct.real - z_0_book.real) <= 0.0025 and abs(z_0_direct.imag - z_0_book.imag) <= 0.0015


def test_the_earth_wires_agree_with_section_16_4_of_oeding_and_oswald():
    """The loop of an earth wire Al/St 240/40 with earth return is (0.172 + j0.730) Ohm/km at 100 Ohm*m
    (p. 792), its reduction factor 0.67 (p. 790, read from Bild 16.13, where the Donau tower of 220 kV
    has about 20 m between conductor and earth wire); steel ropes lie at 0.97 to 0.98 in that figure."""
    conductor = CONDUCTORS["243-AL1/39-ST1A"]
    geometry = dataclasses.replace(LINE_GEOMETRIES[220.0], earthing_conductor_distance_m=20.0)
    line = overhead_line_type(OverheadLineData(conductor, geometry, conductor))
    z_s, z_m = (_per_km(line, "self_impedance_formula", 100.0, 50.0), _per_km(line, "mutual_impedance_formula", 100.0, 50.0))
    assert abs(z_s - (0.172 + 0.730j)) <= 0.005
    assert abs(1 - z_m / z_s) == pytest.approx(0.67, abs=0.005)
    steel = gi.standard_branch_types()["243-AL1/39-ST1A 110 kV overhead line, earth wire St 50"]
    assert 0.97 <= float(_r(steel, 50.0)) <= 0.98
    assert (steel.conductor_material, steel.cross_section_mm2) == ("Steel", 50.0)


def test_a_line_with_an_earthing_conductor_needs_its_distance():
    with pytest.raises(ValueError, match="no distance to an earthing conductor"):
        overhead_line_type(OverheadLineData(CONDUCTORS["94-AL1/15-ST1A"], LINE_GEOMETRIES[20.0], CONDUCTORS["St 50"]))


def test_the_library_has_ten_electrode_presets():
    assert list(gi.standard_bus_types()) == [
        "Substation ring 2.5 m, 4 rods 2.5 m", "House foundation 10 x 10 m", "Rod 2.5 m", "Rod 5 m",
        "House ring electrode 15 x 5 m", "Cable distribution cabinet, rod 3 m",
        "Transformer station ring 5 x 5 m, rod 6 m", "Transformer station ring 5 x 5 m, 2 rods 12 m at 5 m",
        "Substation mesh 50 x 100 m, meshes 10 x 10 m", "Substation mesh 200 x 200 m, meshes 10 x 10 m"]


@pytest.mark.parametrize("name, length, width, conductor", [
    ("Substation mesh 50 x 100 m, meshes 10 x 10 m", 50.0, 100.0, 6 * 100.0 + 11 * 50.0),
    ("Substation mesh 200 x 200 m, meshes 10 x 10 m", 200.0, 200.0, 2 * 21 * 200.0),
])
def test_the_meshes_agree_with_the_formula_of_laurent_and_niemann(name, length, width, conductor):
    """Second way: R = rho / (2 D) + rho / L, D the diameter of the circle of the same area, L the buried length."""
    preset = gi.standard_bus_types()[name]
    diameter = math.sqrt(4 * length * width / math.pi)
    estimate = 100.0 / (2 * diameter) + 100.0 / conductor
    assert abs(preset.characteristic.evaluate(100.0, [50.0]).impedance[0]) == pytest.approx(estimate, rel=0.12)
    assert (preset.system_type, preset.voltage_level) == ("HV/MV", 110.0)


def test_the_house_ring_lies_between_the_plate_and_the_thin_ring():
    """Second way: bounds. A plate of the same area is the lower one, a ring of the same perimeter in
    full space, rho / (pi^2 D) ln(8 D / d), the upper one (the surface roughly halves it)."""
    preset = gi.standard_bus_types()["House ring electrode 15 x 5 m"]
    z = abs(preset.characteristic.evaluate(100.0, [50.0]).impedance[0])
    plate = 100.0 / (2 * math.sqrt(4 * 75.0 / math.pi))
    ring_diameter = 40.0 / math.pi
    ring = 100.0 / (math.pi**2 * ring_diameter) * math.log(8 * ring_diameter / 0.01)
    assert plate < z < ring


def test_more_electrode_means_less_impedance():
    presets = gi.standard_bus_types()
    z = {name: abs(preset.characteristic.evaluate(100.0, [50.0]).impedance[0]) for name, preset in presets.items()}
    assert (z["Transformer station ring 5 x 5 m, 2 rods 12 m at 5 m"] < z["Transformer station ring 5 x 5 m, rod 6 m"]
            < z["Cable distribution cabinet, rod 3 m"])
    assert z["Substation mesh 200 x 200 m, meshes 10 x 10 m"] < z["Substation mesh 50 x 100 m, meshes 10 x 10 m"]
    assert z["House ring electrode 15 x 5 m"] < z["Rod 5 m"]


@pytest.mark.parametrize("name, length", [("Rod 2.5 m", 2.5), ("Rod 5 m", 5.0),
                                          ("Cable distribution cabinet, rod 3 m", 3.0)])
def test_the_rods_agree_with_dwights_closed_form(name, length):
    rod = gi.standard_bus_types()[name]
    values = rod.characteristic.evaluate(100.0, [50.0])
    dwight = 100.0 / (2 * math.pi * length) * (math.log(4 * length / 0.005) - 1)  # wire radius 5 mm
    assert abs(values.impedance[0]) == pytest.approx(dwight, rel=0.03)


@pytest.mark.parametrize("name", list(gi.standard_bus_types()))
def test_every_preset_scales_with_rho_in_homogeneous_soil(name):
    preset = gi.standard_bus_types()[name].characteristic
    z = [abs(cmath.rect(1, 0) * preset.evaluate(rho, [50.0]).impedance[0]) for rho in preset.rho_Ohm_m]
    for rho, value in zip(preset.rho_Ohm_m, z, strict=True):
        assert value / rho == pytest.approx(z[0] / preset.rho_Ohm_m[0], rel=0.01)
    assert preset.k_touch is not None and preset.impedance_source == "table"
    assert preset.provenance is not None and preset.provenance.solver == "mom"


@pytest.mark.parametrize("name", list(gi.standard_bus_types()))
def test_a_preset_works_as_the_type_of_a_bus(name):
    preset = gi.standard_bus_types()[name]
    net = gi.create_network(name="one", frequencies=[50.0, 250.0])
    bus = gi.create_bus(name="S", type=preset, specific_earth_resistance=100.0, network=net)
    expected = preset.characteristic.evaluate(100.0, [50.0, 250.0]).impedance
    assert [complex(bus.impedance[f]) for f in (50.0, 250.0)] == pytest.approx(list(expected), rel=1e-12)
    # The fitted formula of the type stays close to the table at the grid points.
    formula = complex(gi.create_bus(name="T", type=preset.model_copy(update={"characteristic": None}),
                                    specific_earth_resistance=100.0, network=net).impedance[50.0])
    assert abs(formula) == pytest.approx(abs(expected[0]), rel=0.05)


def _page_rows(title):
    """The table rows under ``## title`` of the reference page, as lists of cells."""
    text = (pathlib.Path(gi.__file__).parents[2] / "docs" / "reference" / "standard-types.md").read_text(encoding="utf-8")
    section = text.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| ") and not line.startswith("| Type")]
    return {cells[0]: cells[1:] for cells in ([c.strip() for c in row.strip("|").split("|")] for row in rows)}


def _r(cable, f):
    z_s, z_m = (_per_km(cable, "self_impedance_formula", 100.0, f), _per_km(cable, "mutual_impedance_formula", 100.0, f))
    return f"{abs(1 - z_m / z_s):.4f}"


def test_the_reference_page_shows_the_numbers_of_the_library():
    types = gi.standard_branch_types()
    mv = _page_rows("20 kV cable systems")
    assert list(mv) == [row.designation for row in MV_CABLES]
    for row in MV_CABLES:
        cable = types[row.designation]
        assert mv[row.designation] == [
            f"{row.conductor_resistance:g}", f"{row.screen_cross_section_mm2:g}", f"{row.screen_resistance:g}",
            f"{row.diameter_over_insulation_mm:g}", f"{row.outer_diameter_mm:g}", _r(cable, 50.0), _r(cable, 250.0),
            f"{cable.cross_section_mm2:g}", f"{row.capacitance_nf_per_km:g}"]
    lv = _page_rows("LV cables")
    assert list(lv) == [row.designation for row in LV_CABLES]
    for row in LV_CABLES:
        cable = types[row.designation]
        assert lv[row.designation] == [
            f"{row.cross_section_mm2:g}", f"{cable.cross_section_mm2:g}", f"{row.conductor_resistance:g}",
            f"{row.pen_resistance or row.conductor_resistance:g}", f"{row.insulation_thickness_mm:g}",
            f"{row.outer_diameter_mm:g}", _r(cable, 50.0), _r(cable, 250.0)]
    open_lines = _page_rows("Overhead lines without earth wire")
    assert list(open_lines) == OPEN_NAMES
    for row in OPEN_LINES:
        line = overhead_line_type(row)
        assert open_lines[line.name] == [
            f"{row.conductor.conductor_resistance:g}", f"{row.conductor.diameter_mm:g}",
            f"{abs(_per_km(line, 'phase_impedance_formula', 100.0, 50.0)):.4f}",
            f"{abs(_per_km(line, 'phase_impedance_formula', 100.0, 250.0)):.4f}", f"{line.c_earth_nf_per_km:g}"]
    wired = {"Low-voltage overhead lines with PEN": [], "Overhead lines with earth wire": []}
    for row in WIRED_LINES:
        wired["Overhead lines with earth wire" if row.geometry.voltage_level >= 110.0 else
              "Low-voltage overhead lines with PEN"].append(row)
    for title, rows in wired.items():
        printed = _page_rows(title)
        assert list(printed) == [overhead_line_type(row).name for row in rows]
        for row in rows:
            line, wire = overhead_line_type(row), row.earthing_conductor
            assert printed[line.name] == [
                f"{wire.conductor_resistance:g}", f"{wire.diameter_mm:g}", f"{wire.relative_permeability:g}",
                f"{row.geometry.earthing_conductor_distance_m:g}", f"{line.cross_section_mm2:g}",
                _r(line, 50.0), _r(line, 250.0)]
    electrodes = _page_rows("Earth electrodes")
    presets = gi.standard_bus_types()
    assert list(electrodes) == list(presets)
    for name, preset in presets.items():
        values = preset.characteristic.evaluate(100.0, [50.0])
        assert electrodes[name] == [preset.system_type, f"{abs(values.impedance[0]):.4g}", f"{values.k_touch[0]:.3f}"]

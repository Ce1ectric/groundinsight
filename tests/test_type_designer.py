# tests/test_type_designer.py
"""
The type designer (``groundinsight.library.designer``), each number a second way.

* Cables: with the data-sheet values of a library row the designer writes the
  formulas of :func:`cable_system_type` character for character; with the few
  accessible values alone (materials, cross-sections, voltage level) the
  estimated geometry moves the reduction factor by less than half a per cent.
* Formation: the bundle radius of a flat formation against the closed form of
  this file, and the reduction factor against the matrix reduction of the
  three screens, written here with NumPy.
* Screen material, temperature, a common screen and a screen bonded at one
  end against hand calculations with Carson's term of this file.
* Overhead lines: every line of the library character for character; a
  changed distance and two earth wires against the closed forms.
* The figures of the preview against the formulas of the type, evaluated in
  a network, and a one-branch network solved with ``run_fault``.
"""

import math
import warnings

import numpy as np
import pytest

import groundinsight as gi
from groundinsight.library import (
    CONDUCTORS,
    LINE_GEOMETRIES,
    MV_CABLES,
    OVERHEAD_LINES,
    CableDesign,
    OverheadLineDesign,
    branch_design_options,
    cable_system_type,
    design_branch_type,
    overhead_line_type,
)

FORMULAS = ("self_impedance_formula", "mutual_impedance_formula", "phase_impedance_formula")


def carson(radius_m, rho=100.0, f=50.0, resistance=0.0):
    """Loop of a conductor with earth return per km, written out here."""
    return complex(resistance + math.pi**2 * 1e-4 * f,
                   4 * math.pi * 1e-4 * f * math.log(658 * math.sqrt(rho / f) / radius_m))


def screens_reduced(resistance, r_screen, distances, rho=100.0, f=50.0):
    """Reduction factors of three bonded screens for a fault in each core: the 3 x 3 reduction."""
    d12, d23, d13 = distances
    geometry = np.array([[r_screen, d12, d13], [d12, r_screen, d23], [d13, d23, r_screen]])
    coupling = np.vectorize(lambda d: carson(d, rho, f))(geometry)
    z_ss = coupling + np.eye(3) * resistance
    ones = np.ones(3)
    admittance = np.linalg.solve(z_ss, ones)
    return [abs(1 - admittance @ coupling[:, phase]) for phase in range(3)]   # Z_m/Z_s = 1^T Z_ss^-1 z_c


def per_km(branch_type, formula, rho=100.0, f=50.0):
    """A formula of the type as the library evaluates it: a 1 km branch in a network."""
    station = gi.BusType(name="station", system_type="Substation", voltage_level=20.0, impedance_formula="1.0")
    net = gi.create_network(name="km", frequencies=[f])
    for bus in ("A", "B"):
        gi.create_bus(name=bus, type=station, network=net)
    branch = gi.create_branch(name="K", type=branch_type, from_bus="A", to_bus="B", length=1.0,
                              specific_earth_resistance=rho, network=net)
    return complex(getattr(branch, formula.replace("_formula", ""))[f])


def from_row(row, **changes):
    """The design that states every data-sheet value of a library row."""
    values = dict(
        conductor_material=row.conductor_material, conductor_cross_section_mm2=_area(row.designation),
        screen_material="Cu", screen_cross_section_mm2=row.screen_cross_section_mm2, voltage_level=20.0,
        conductor_resistance=row.conductor_resistance, screen_resistance=row.screen_resistance,
        diameter_over_insulation_mm=row.diameter_over_insulation_mm,
        insulation_thickness_mm=row.insulation_thickness_mm, outer_diameter_mm=row.outer_diameter_mm,
        capacitance_nf_per_km=row.capacitance_nf_per_km)
    values.update(changes)
    return CableDesign(**values)


def _area(designation):
    """Conductor cross-section in a designation such as ``NA2XS(F)2Y 1x150RM/25 12/20 kV``."""
    return float(designation.split("1x")[1].split("RM")[0])


# --- cables -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("row", MV_CABLES, ids=lambda row: row.designation)
def test_data_sheet_values_give_the_library_type(row):
    designed = design_branch_type(from_row(row)).branch_type
    library = cable_system_type(row)
    for formula in FORMULAS:
        assert getattr(designed, formula) == getattr(library, formula)
    assert designed.grounding_conductor and designed.conductor_material == "Cu"
    assert designed.cross_section_mm2 == library.cross_section_mm2
    assert designed.c_shield_nf_per_km == library.c_shield_nf_per_km
    assert designed.voltage_level == 20.0


@pytest.mark.parametrize("row", MV_CABLES, ids=lambda row: row.designation)
def test_accessible_values_alone_come_within_half_a_per_cent(row):
    result = design_branch_type(CableDesign(
        conductor_material=row.conductor_material, conductor_cross_section_mm2=_area(row.designation),
        screen_material="Cu", screen_cross_section_mm2=row.screen_cross_section_mm2, voltage_level=20.0))
    library = cable_system_type(row)
    reference = abs(1 - per_km(library, "mutual_impedance_formula") / per_km(library, "self_impedance_formula"))
    assert result.figures["r"] == pytest.approx(reference, rel=0.005)
    assert any("estimated" in note for note in result.assumptions)
    assert result.branch_type.c_shield_nf_per_km == pytest.approx(row.capacitance_nf_per_km, rel=0.10)


def test_a_given_diameter_is_not_reported_as_an_estimate():
    row = MV_CABLES[1]
    assert not any("estimated" in note for note in design_branch_type(from_row(row)).assumptions)


@pytest.mark.parametrize(("material", "area", "expected"), [
    ("Cu", 25.0, 0.727),                      # EN 60228
    ("Al", 25.0, 1.20),                       # EN 60228
    ("Al", 30.0, 28.264 / 30.0),              # no table value: resistivity / area
    ("Pb", 25.0, 214.0 / 25.0),
])
def test_screen_resistance_follows_material_and_cross_section(material, area, expected):
    row = MV_CABLES[1]
    result = design_branch_type(from_row(row, screen_material=material, screen_cross_section_mm2=area,
                                         screen_resistance=None))
    assert result.figures["R_earthing_Ohm_per_km"] == pytest.approx(expected, rel=1e-4)
    z_s = per_km(result.branch_type, "self_impedance_formula")
    assert z_s.real == pytest.approx(expected / 3 + math.pi**2 * 1e-4 * 50, rel=1e-4)


def test_a_worse_screen_material_raises_the_reduction_factor():
    row = MV_CABLES[1]
    factors = [design_branch_type(from_row(row, screen_material=m, screen_resistance=None)).figures["r"]
               for m in ("Cu", "Al", "Pb")]
    assert factors == sorted(factors) and factors[0] < factors[1] < factors[2]


def test_a_lead_sheath_has_no_thermal_data():
    row = MV_CABLES[1]
    designed = design_branch_type(from_row(row, screen_material="Pb", screen_resistance=None)).branch_type
    assert designed.conductor_material is None and designed.cross_section_mm2 is None


@pytest.mark.parametrize("spacing", [None, 70.0, 200.0])
def test_flat_formation_uses_the_mean_distance(spacing):
    row = MV_CABLES[1]                                   # NA2XS(F)2Y 1x150RM/25
    result = design_branch_type(from_row(row, formation="flat", axial_spacing_mm=spacing))
    axis = (spacing or row.outer_diameter_mm) * 1e-3
    r_screen = (row.diameter_over_insulation_mm / 2 + 0.6 + 0.4 + 0.75 / 2) * 1e-3
    gmr = (r_screen * 2 ** (2 / 3) * axis**2) ** (1 / 3)
    assert result.figures["GMR_earthing_m"] == pytest.approx(gmr, rel=1e-6)
    z_m = carson(gmr)
    z_s = row.screen_resistance / 3 + z_m
    assert per_km(result.branch_type, "self_impedance_formula") == pytest.approx(z_s, rel=1e-6)
    assert per_km(result.branch_type, "mutual_impedance_formula") == pytest.approx(z_m, rel=1e-6)
    exact = screens_reduced(row.screen_resistance, r_screen, (axis, axis, 2 * axis))
    assert result.figures["r"] == pytest.approx(float(np.mean(exact)), rel=1e-3)
    assert result.figures["r_exact_mean"] == pytest.approx(float(np.mean(exact)), rel=1e-6)
    assert result.figures["r_exact_max"] == pytest.approx(max(exact), rel=1e-6)


def test_flat_spacing_raises_the_reduction_factor():
    row = MV_CABLES[1]
    factors = [design_branch_type(from_row(row, formation=f, axial_spacing_mm=a)).figures["r"]
               for f, a in (("trefoil", None), ("flat", None), ("flat", 70.0), ("flat", 200.0))]
    assert factors == sorted(factors)
    assert factors == pytest.approx([0.3362, 0.3404, 0.3536, 0.3753], abs=2e-4)


def test_trefoil_bundle_is_exact_and_spacing_enters():
    row = MV_CABLES[1]
    result = design_branch_type(from_row(row, axial_spacing_mm=100.0))
    r_screen = (row.diameter_over_insulation_mm / 2 + 0.6 + 0.4 + 0.75 / 2) * 1e-3
    exact = screens_reduced(row.screen_resistance, r_screen, (0.1, 0.1, 0.1))
    assert result.figures["r"] == pytest.approx(exact[0], rel=1e-6)
    assert result.figures["r_exact_mean"] == pytest.approx(result.figures["r"], rel=1e-6)


def test_screen_bonded_at_one_end_is_no_earthing_conductor():
    row = MV_CABLES[1]
    result = design_branch_type(from_row(row, bonding="single-point"))
    designed = result.branch_type
    assert not designed.grounding_conductor
    assert designed.self_impedance_formula == "nan" and designed.mutual_impedance_formula == "0*l"
    r_core = math.exp(-0.25) * (row.diameter_over_insulation_mm / 2 - row.insulation_thickness_mm - 0.6) * 1e-3
    assert per_km(designed, "phase_impedance_formula") == pytest.approx(
        carson(r_core, resistance=row.conductor_resistance), rel=1e-6)
    assert result.figures["r"] == 1.0
    assert designed.cross_section_mm2 is None


def test_three_core_cable_with_a_common_screen():
    design = CableDesign(conductor_material="Al", conductor_cross_section_mm2=150.0, screen_material="Cu",
                         screen_cross_section_mm2=70.0, voltage_level=0.4, construction="three-core",
                         screen_diameter_mm=40.0)
    result = design_branch_type(design)
    z_m = carson(0.020)
    z_s = 0.268 + z_m                                      # Cu 70 mm², EN 60228
    assert per_km(result.branch_type, "self_impedance_formula") == pytest.approx(z_s, rel=1e-6)
    assert per_km(result.branch_type, "mutual_impedance_formula") == pytest.approx(z_m, rel=1e-6)
    assert result.figures["r"] == pytest.approx(abs(0.268 / z_s), rel=1e-6)
    assert result.branch_type.cross_section_mm2 == 70.0
    core = carson(math.exp(-0.25) * math.sqrt(150.0 / math.pi) * 1e-3, resistance=0.206)
    assert per_km(result.branch_type, "phase_impedance_formula") == pytest.approx(core - z_m**2 / z_s, rel=1e-6)


def test_temperature_raises_resistances_and_reduction_factor():
    row = MV_CABLES[1]
    cold = design_branch_type(from_row(row))
    warm = design_branch_type(from_row(row, temperature_C=70.0))
    assert warm.figures["R_earthing_Ohm_per_km"] == pytest.approx(0.727 * (1 + 0.00393 * 50), rel=1e-5)
    assert warm.figures["R_conductor_Ohm_per_km"] == pytest.approx(0.206 * (1 + 0.00403 * 50), rel=1e-5)
    assert warm.figures["r"] > cold.figures["r"]
    z_m = per_km(cold.branch_type, "mutual_impedance_formula")
    assert warm.figures["r"] == pytest.approx(
        abs(1 - z_m / (0.727 * (1 + 0.00393 * 50) / 3 + z_m)), rel=1e-5)
    assert "70 °C" in warm.branch_type.name and "70 °C" in warm.branch_type.description


@pytest.mark.parametrize(("changes", "fragment"), [
    ({"conductor_cross_section_mm2": 0.0}, "conductor_cross_section_mm2"),
    ({"screen_cross_section_mm2": -25.0}, "screen_cross_section_mm2"),
    ({"conductor_material": "Fe"}, "conductor_material"),
    ({"screen_material": "Ag"}, "screen_material"),
    ({"formation": "square"}, "formation"),
    ({"construction": "four-core"}, "construction"),
    ({"bonding": "none"}, "bonding"),
    ({"axial_spacing_mm": 5.0}, "axial_spacing_mm"),
    ({"temperature_C": 400.0}, "temperature_C"),
    ({"voltage_level": 110.0, "diameter_over_insulation_mm": None, "insulation_thickness_mm": None},
     "diameter_over_insulation_mm"),
    ({"conductor_cross_section_mm2": 155.0, "conductor_resistance": None}, "conductor_resistance"),
    ({"construction": "three-core"}, "screen_diameter_mm"),
])
def test_cable_inputs_out_of_range_are_refused_by_name(changes, fragment):
    with pytest.raises(ValueError, match=fragment):
        design_branch_type(from_row(MV_CABLES[1], **changes))


def test_a_cable_of_another_voltage_level_needs_its_diameters_only():
    result = design_branch_type(from_row(MV_CABLES[1], voltage_level=110.0))
    assert result.branch_type.voltage_level == 110.0 and "110 kV" in result.branch_type.name


# --- overhead lines -----------------------------------------------------------------------------------

@pytest.mark.parametrize("line", OVERHEAD_LINES, ids=lambda line: overhead_line_type(line).name)
def test_library_lines_come_out_character_for_character(line):
    wire = line.earthing_conductor
    design = OverheadLineDesign(conductor=line.conductor.designation, voltage_level=line.geometry.voltage_level,
                                earthing_conductor=wire.designation if wire else None, bundle=line.bundle,
                                bundle_spacing_m=line.bundle_spacing_m)
    assert design_branch_type(design).branch_type == overhead_line_type(line)


def test_line_distances_replace_the_typical_geometry():
    design = OverheadLineDesign(conductor="243-AL1/39-ST1A", voltage_level=110.0, earthing_conductor="St 50",
                                earthing_conductor_distance_m=5.0, phase_distance_m=4.5)
    result = design_branch_type(design)
    assert per_km(result.branch_type, "mutual_impedance_formula") == pytest.approx(carson(5.0), rel=1e-9)
    typical = design_branch_type(OverheadLineDesign(conductor="243-AL1/39-ST1A", voltage_level=110.0,
                                                    earthing_conductor="St 50"))
    assert result.figures["r"] < typical.figures["r"]          # a closer earth wire couples better
    assert result.branch_type.name != typical.branch_type.name
    assert "5 m" in result.branch_type.description


def test_two_earth_wires_are_one_equivalent_conductor():
    wire = CONDUCTORS["44-AL1/32-ST1A"]
    design = OverheadLineDesign(conductor="243-AL1/39-ST1A", voltage_level=110.0,
                                earthing_conductor=wire.designation, earth_wires=2, earth_wire_spacing_m=8.0)
    result = design_branch_type(design)
    single = math.exp(-wire.relative_permeability / 4) * wire.diameter_mm / 2 * 1e-3
    z_s = carson(math.sqrt(single * 8.0), resistance=wire.conductor_resistance / 2)
    assert per_km(result.branch_type, "self_impedance_formula") == pytest.approx(z_s, rel=1e-5)
    assert result.branch_type.cross_section_mm2 == pytest.approx(2 * wire.cross_section_mm2)
    one = design_branch_type(OverheadLineDesign(conductor="243-AL1/39-ST1A", voltage_level=110.0,
                                                earthing_conductor=wire.designation))
    assert result.figures["r"] < one.figures["r"]
    assert "2 x" in result.branch_type.name


def test_a_line_of_another_voltage_level_needs_its_distances():
    with pytest.raises(ValueError, match="phase_distance_m"):
        design_branch_type(OverheadLineDesign(conductor="94-AL1/15-ST1A", voltage_level=30.0))
    result = design_branch_type(OverheadLineDesign(conductor="94-AL1/15-ST1A", voltage_level=30.0,
                                                   phase_distance_m=2.2, mean_height_m=7.0))
    assert result.branch_type.voltage_level == 30.0 and not result.branch_type.grounding_conductor
    assert result.figures["r"] == 1.0 and result.branch_type.c_earth_nf_per_km is not None


@pytest.mark.parametrize(("changes", "fragment"), [
    ({"conductor": "999-AL1"}, "conductor"),
    ({"earthing_conductor": "rope"}, "earthing_conductor"),
    ({"phase_distance_m": 0.0}, "phase_distance_m"),
    ({"earthing_conductor": "St 50", "earthing_conductor_distance_m": -1.0}, "earthing_conductor_distance_m"),
    ({"bundle": 0}, "bundle"),
    ({"earthing_conductor": "St 50", "earth_wires": 3}, "earth_wires"),
    ({"earthing_conductor": "St 50", "earth_wires": 2}, "earth_wire_spacing_m"),
    ({"voltage_level": 20.0, "earthing_conductor": "St 50"}, "earthing_conductor_distance_m"),
])
def test_line_inputs_out_of_range_are_refused_by_name(changes, fragment):
    values = {"conductor": "243-AL1/39-ST1A", "voltage_level": 110.0}
    values.update(changes)
    with pytest.raises(ValueError, match=fragment):
        design_branch_type(OverheadLineDesign(**values))


# --- figures, names, networks -------------------------------------------------------------------------

DESIGNS = [
    CableDesign(),
    CableDesign(conductor_material="Cu", conductor_cross_section_mm2=240.0, screen_cross_section_mm2=25.0,
                voltage_level=10.0, formation="flat", axial_spacing_mm=120.0, temperature_C=65.0),
    CableDesign(screen_material="Al", screen_cross_section_mm2=50.0, voltage_level=30.0),
    CableDesign(construction="three-core", screen_material="Pb", screen_cross_section_mm2=180.0,
                screen_diameter_mm=55.0, voltage_level=10.0),
    OverheadLineDesign(),
    OverheadLineDesign(conductor="243-AL1/39-ST1A", voltage_level=110.0, earthing_conductor="St 50"),
    OverheadLineDesign(conductor="48-AL1/8-ST1A", voltage_level=0.4, earthing_conductor="48-AL1/8-ST1A"),
]


@pytest.mark.parametrize("design", DESIGNS, ids=lambda design: design_branch_type(design).branch_type.name)
@pytest.mark.parametrize(("rho", "f"), [(100.0, 50.0), (1000.0, 250.0)])
def test_figures_are_the_formulas_of_the_type(design, rho, f):
    result = design_branch_type(design, rho=rho, frequency=f)
    z_m = per_km(result.branch_type, "mutual_impedance_formula", rho, f)
    z_p = per_km(result.branch_type, "phase_impedance_formula", rho, f)
    figures = result.figures
    assert (figures["rho"], figures["f"]) == (rho, f)
    assert complex(figures["Z_mutual_re"], figures["Z_mutual_im"]) == pytest.approx(z_m, rel=1e-9, abs=1e-15)
    assert complex(figures["Z_phase_re"], figures["Z_phase_im"]) == pytest.approx(z_p, rel=1e-9)
    if not result.branch_type.grounding_conductor:
        assert figures["r"] == 1.0 and "Z_self_re" not in figures
        return
    z_s = per_km(result.branch_type, "self_impedance_formula", rho, f)
    assert complex(figures["Z_self_re"], figures["Z_self_im"]) == pytest.approx(z_s, rel=1e-9)
    assert figures["r"] == pytest.approx(abs(1 - z_m / z_s), rel=1e-9)
    assert 0 < figures["r"] < 1


@pytest.mark.parametrize("design", DESIGNS, ids=lambda design: design_branch_type(design).branch_type.name)
def test_a_designed_type_solves_in_a_network(design):
    """One cable from an ideally earthed source to the fault: r = |1 - Z_m/Z_s|."""
    result = design_branch_type(design)
    ideal = gi.BusType(name="ideal", system_type="Substation", voltage_level=20.0, impedance_formula="1e-9")
    station = gi.BusType(name="station", system_type="Station", voltage_level=20.0, impedance_formula="2.0")
    net = gi.create_network(name="one", frequencies=[50.0])
    gi.create_bus(name="A", type=ideal, network=net)
    gi.create_bus(name="B", type=station, network=net)
    gi.create_branch(name="K", type=result.branch_type, from_bus="A", to_bus="B", length=1.3,
                     specific_earth_resistance=100.0, network=net)
    gi.create_source(name="Q", bus="A", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus="B", network=net)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        gi.run_fault(net, "F")
    row = next(r for r in net.res_fault("F").iter_rows(named=True) if r["frequency_Hz"] == 50.0)
    assert row["r"] == pytest.approx(result.figures["r"], rel=1e-6)


def test_names_tell_designs_apart_and_can_be_given():
    names = [design_branch_type(design).branch_type.name for design in DESIGNS]
    assert len(set(names)) == len(names)
    assert design_branch_type(CableDesign(), name="Ring Nord").branch_type.name == "Ring Nord"
    default = design_branch_type(CableDesign()).branch_type
    assert default.name == "3 x 1x150 Al / 25 Cu, 20 kV cable, trefoil"
    assert "designer" in default.description.lower()


def test_options_list_what_a_form_offers():
    options = branch_design_options()
    assert options["conductor_materials"] == ["Al", "Cu"]
    assert options["screen_materials"] == ["Cu", "Al", "Pb"]
    assert 150.0 in options["conductor_cross_sections_mm2"] and 25.0 in options["screen_cross_sections_mm2"]
    assert options["cable_voltage_levels"] == [10.0, 20.0, 30.0]
    assert options["constructions"] == ["single-core", "three-core"]
    assert options["formations"] == ["trefoil", "flat"]
    assert options["bondings"] == ["both-ends", "single-point"]
    assert options["line_conductors"] == list(CONDUCTORS)
    assert options["line_voltage_levels"] == sorted(LINE_GEOMETRIES)
    geometry = options["line_geometries"][110.0]
    assert geometry["phase_distance_m"] == LINE_GEOMETRIES[110.0].phase_distance_m
    assert geometry["earthing_conductor_distance_m"] == 10.8 and geometry["earthing_conductor"] == "earth wire"
    assert options["line_geometries"][0.4]["earthing_conductor"] == "PEN"


def test_the_designer_is_exported_from_the_top_level():
    for name in ("CableDesign", "OverheadLineDesign", "design_branch_type", "branch_design_options"):
        assert getattr(gi, name) is getattr(gi.library, name) and name in gi.__all__


def test_an_unknown_design_is_refused():
    with pytest.raises(TypeError, match="CableDesign"):
        design_branch_type({"conductor": "Al"})


# --- documentation ------------------------------------------------------------------------------------

def test_the_how_to_shows_what_the_snippet_prints(monkeypatch, tmp_path, capsys):
    import pathlib
    import re
    import runpy

    docs = pathlib.Path(gi.__file__).resolve().parents[2] / "docs"
    monkeypatch.chdir(tmp_path)
    runpy.run_path(str(docs / "snippets" / "type_designer.py"), run_name="__main__")
    printed = [line.rstrip() for line in capsys.readouterr().out.splitlines() if line.strip()]
    page = (docs / "howto" / "types-from-datasheets.md").read_text(encoding="utf-8")
    shown = {line.rstrip() for block in re.findall(r"^```text\n(.*?)^```", page, re.M | re.S)
             for line in block.splitlines()}
    table = [line for line in printed if not line.startswith(("3 x 1x150", "  "))]
    assert len(table) == 10 and all(line in shown for line in table), [l for l in table if l not in shown]
    assert "at most 0.22 %" in page                    # the largest deviation over the library rows

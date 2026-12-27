# tests/test_fault_sweep.py
"""
A fault at every bus in one call: ``gi.run_fault_sweep``.

``run_fault`` has the fault in its matrix; the sweep leaves it out, factorises
once per frequency and closes the fault afterwards. The two share the tables
of the network and part from there, so each checks the other. What they share
is checked by hand and by a solver that knows nothing of the package:

* closed forms for two stations, and limits whose result is known: an ideal
  electrode and none, a very short and a very long cable, an overhead line
  without earth wire;
* the reference solver (:mod:`tests._reference_mna`) at every location of
  random networks and of networks with cables in one trench;
* ``run_fault`` on random networks in which every feature of a network meets
  every other (:mod:`tests._random_networks`): the whole table, the refused
  locations with their reasons, the diagnostics with the locations they name.

The rest is what a caller relies on: messages, order of the table, progress
and cancellation, a network that is left alone, and that the number of
factorisations does not grow with the number of locations.
"""

from __future__ import annotations

import functools
import math
import warnings
from typing import Dict, List, NamedTuple, Optional, Set

import numpy as np
import polars as pl
import pytest

import groundinsight as gi
from groundinsight.api.examples import build_minimal
from groundinsight.models.core_models import RES_FAULT_SCHEMA, _fault_key_figures, largest_per_column
from groundinsight.simulation import _fault_ports
from tests import _random_networks, _reference_mna as ref, _trench_cases
from tests._random_networks import BRANCH_TYPES, CONDUCTORS

FEEDING_BUS = "FAULT_AT_FEEDING_BUS"


# --------------------------------------------------------------------------
# networks and readings
# --------------------------------------------------------------------------


def _line(kinds: List[str], electrodes: List[Optional[complex]], *, km: float = 2.0, level: Optional[float] = None,
          frequencies=(50.0,), source: Optional[complex] = 1000.0) -> gi.Network:
    """Stations ``A``, ``B``, ``C`` ... in a row, 50 Hz values; a current source at ``A``; ``None``: no electrode."""
    net = gi.create_network(name="line", frequencies=list(frequencies))
    for name, z in zip("ABCDEFGHIJ", electrodes, strict=False):
        formula = "nan" if z is None else f"{complex(z).real!r} + j*{complex(z).imag!r}*f/50"
        gi.create_bus(name=name, network=net, type=gi.BusType(
            name=f"station {name}", system_type="station", voltage_level=20.0, impedance_formula=formula))
    for start, end, kind in zip("ABCDEFGHI", "BCDEFGHIJ", kinds, strict=False):
        gi.create_branch(name=start + end, type=BRANCH_TYPES[level][kind], from_bus=start, to_bus=end, length=km,
                         network=net)
    if source is not None:
        gi.create_source(name="Q", bus="A", values=dict.fromkeys(net.frequencies, source), network=net)
    return net


def _rows(sweep: gi.FaultSweepResult, frequency: Optional[float] = 50.0) -> Dict[str, dict]:
    """The rows of one frequency by fault bus, for ``None`` the RMS rows."""
    table = sweep.to_polars()
    chosen = table.filter(pl.col("is_rms") if frequency is None else pl.col("frequency_Hz") == frequency)
    return {row["fault_bus"]: row for row in chosen.iter_rows(named=True)}


def _phasor(row: dict, quantity: str, unit: str) -> complex:
    """A quantity of the table with its angle."""
    return row[f"{quantity}_{unit}"] * np.exp(1j * math.radians(row[f"{quantity}_degree"]))


def _quiet_sweep(*args, **kwargs) -> gi.FaultSweepResult:
    """A sweep whose warnings the test reads from ``diagnostics`` or not at all."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return gi.run_fault_sweep(*args, **kwargs)


# --------------------------------------------------------------------------
# by hand: two stations
# --------------------------------------------------------------------------


class _ByHand(NamedTuple):
    fault_current: complex
    voltage: complex
    impedance: complex
    factor: float


def _two_stations(kind: str, km: float, r_a: complex, r_b: complex, source: complex, z_src: Optional[complex]) -> _ByHand:
    """
    A fault at station B fed from station A over one cable, from the two loops.

    The screen carries the current back that its own voltage drop and the
    induced one leave it: ``I_s = I_F (R_A + R_B + Z_m) / (Z_s + R_A + R_B)``.
    """
    z_s, z_m, z_p = (z * km for z in CONDUCTORS[kind])
    back = (r_a + r_b + z_m) / (z_s + r_a + r_b)
    loop = z_p - z_m + (z_s - z_m) * back
    current = source if z_src is None else source / (z_src + loop)
    return _ByHand(current, r_b * current * (1 - back), 1 / (1 / r_b + 1 / (z_s + r_a)), abs((z_s - z_m) / (z_s + r_a)))


@pytest.mark.parametrize("z_src", [None, 0.5 + 2j], ids=["current source", "voltage source"])
@pytest.mark.parametrize("km", [0.3, 2.0, 8.0])
@pytest.mark.parametrize("kind", list(CONDUCTORS))
def test_two_stations_by_hand(kind, km, z_src):
    r_a, r_b, value = 0.4 + 0.1j, 5.0, 1000.0 if z_src is None else 11547.0
    net = _line([kind], [r_a, r_b], km=km, source=None if z_src else value)
    if z_src:
        gi.create_voltage_source(name="Q", bus="A", voltage={50.0: value}, source_impedance={50.0: z_src}, network=net)
    rows = _rows(gi.run_fault_sweep(net))
    hand = _two_stations(kind, km, r_a, r_b, value, z_src)

    at_b = rows["B"]
    assert _phasor(at_b, "I_F", "A") == pytest.approx(hand.fault_current, rel=1e-9)
    assert _phasor(at_b, "EPR_fault", "V") == pytest.approx(-hand.voltage, rel=1e-9)  # earth-side frame
    assert _phasor(at_b, "Z_E", "Ohm") == pytest.approx(hand.impedance, rel=1e-9)
    assert at_b["U_E_V"] == pytest.approx(abs(hand.voltage), rel=1e-9)
    assert at_b["r"] == pytest.approx(hand.factor, rel=1e-9)
    assert at_b["I_E_A"] == pytest.approx(hand.factor * abs(hand.fault_current), rel=1e-9)
    assert at_b["r"] * at_b["I_F_A"] * at_b["Z_E_Ohm"] == pytest.approx(at_b["U_E_V"], rel=1e-12)

    # In the station of the source the current closes without entering the soil.
    at_a = rows["A"]
    assert at_a["I_F_A"] == pytest.approx(value if z_src is None else abs(value / z_src), rel=1e-9)
    assert (at_a["U_E_V"], at_a["r"], at_a["EPR_max_V"], at_a["EPR_max_bus"]) == (0.0, 0.0, 0.0, "A")
    z_s = CONDUCTORS[kind][0] * km
    assert _phasor(at_a, "Z_E", "Ohm") == pytest.approx(1 / (1 / r_a + 1 / (z_s + r_b)), rel=1e-9)


@pytest.mark.parametrize("z_src", [None, 0.5 + 2j], ids=["current source", "voltage source"])
def test_line_without_earth_wire_by_hand(z_src):
    """No screen: the whole fault current enters the soil at the fault, r = 1 and Z_E is the electrode."""
    r_a, r_b, value = 0.4, 5.0 + 1j, 1000.0 if z_src is None else 11547.0
    net = _line(["no earth wire"], [r_a, r_b], source=None if z_src else value)
    if z_src:
        gi.create_voltage_source(name="Q", bus="A", voltage={50.0: value}, source_impedance={50.0: z_src}, network=net)
    current = value if z_src is None else value / (z_src + CONDUCTORS["35 mm2"][2] * 2.0 + r_a + r_b)
    row = _rows(gi.run_fault_sweep(net))["B"]
    assert row["I_F_A"] == pytest.approx(abs(current), rel=1e-9)
    assert row["U_E_V"] == pytest.approx(abs(current * r_b), rel=1e-9)
    assert row["Z_E_Ohm"] == pytest.approx(abs(r_b), rel=1e-9)
    assert row["r"] == pytest.approx(1.0, rel=1e-9)


# --------------------------------------------------------------------------
# limits
# --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["16 mm2", "25 mm2", "35 mm2"])
def test_electrode_from_ideal_to_none(kind):
    """r and the induced voltage belong to the network; the electrode of the fault station decides U_E between them."""
    z_s, z_m, _ = (z * 2.0 for z in CONDUCTORS[kind])
    rows = {r_b: _rows(gi.run_fault_sweep(_line([kind], [0.5, r_b])))["B"] for r_b in (1e-6, 0.1, 5.0, 100.0, 1e7)}
    for row in rows.values():
        assert row["r"] == pytest.approx(abs((z_s - z_m) / (z_s + 0.5)), rel=1e-6)
    ideal, none = rows[1e-6], rows[1e7]
    assert ideal["U_E_V"] < 1e-3
    assert ideal["Z_E_Ohm"] == pytest.approx(1e-6, rel=1e-5)
    assert none["U_E_V"] == pytest.approx(1000.0 * abs(z_s - z_m), rel=1e-6)
    assert none["Z_E_Ohm"] == pytest.approx(abs(z_s + 0.5), rel=1e-6)
    voltages = [row["U_E_V"] for row in rows.values()]
    assert voltages == sorted(voltages)


@pytest.mark.parametrize("kind", ["16 mm2", "25 mm2", "35 mm2"])
def test_cable_from_very_short_to_very_long(kind):
    z_s, z_m, _ = CONDUCTORS[kind]
    short = _rows(gi.run_fault_sweep(_line([kind], [0.5, 5.0], km=1e-3)))["B"]
    assert short["r"] == pytest.approx(1e-3 * abs(z_s - z_m) / 0.5, rel=1e-2)
    assert short["Z_E_Ohm"] == pytest.approx(0.5 * 5.0 / 5.5, rel=1e-2)
    long = _rows(gi.run_fault_sweep(_line([kind], [0.5, 5.0], km=1e4)))["B"]
    assert long["r"] == pytest.approx(abs(1 - z_m / z_s), rel=1e-3)
    assert long["Z_E_Ohm"] == pytest.approx(5.0, rel=1e-3)


def test_overhead_line_interrupts_the_screens():
    """A feeder of 16, 25 and 35 mm2 screens with a line without earth wire between C and D."""
    kinds = ["35 mm2", "25 mm2", "no earth wire", "16 mm2", "25 mm2"]
    electrodes = [0.2, 5.0, 2.0, 10.0, 3.0, 7.0]
    rows = _rows(gi.run_fault_sweep(_line(kinds, electrodes)))
    # The first station behind it: no screen leads back, no cable couples.
    assert rows["D"]["r"] == pytest.approx(1.0, rel=1e-9)
    assert max(rows[bus]["r"] for bus in "BC") < 0.7
    # Z_E sees each side of the interruption alone.
    before = _rows(gi.run_fault_sweep(_line(kinds[:2], electrodes[:3])))
    behind = _rows(gi.run_fault_sweep(_line(kinds[3:], electrodes[3:])))
    for bus in "ABC":
        assert rows[bus]["Z_E_Ohm"] == pytest.approx(before[bus]["Z_E_Ohm"], rel=1e-12)
        assert rows[bus]["U_E_V"] == pytest.approx(before[bus]["U_E_V"], rel=1e-9)
    for bus, alone in zip("DEF", "ABC", strict=True):
        assert rows[bus]["Z_E_Ohm"] == pytest.approx(behind[alone]["Z_E_Ohm"], rel=1e-12)


# --------------------------------------------------------------------------
# the independent reference solver
# --------------------------------------------------------------------------


def _assert_equals_reference(net: gi.Network, sweep: gi.FaultSweepResult, locations: List[str]) -> int:
    """Compare some locations at every frequency with the reference solver; the number of values that were not 0."""
    counted = 0
    for bus in locations:
        gi.create_fault(name=bus, bus=bus, network=net)
        for freq in net.frequencies:
            row = _rows(sweep, freq)[bus]
            model = ref.reference_network(net, freq, bus)
            solution = ref.solve_package(model)
            level = max(map(abs, solution["u"].values()))
            assert _phasor(row, "I_F", "A") == pytest.approx(solution["I_F"], rel=1e-8, abs=1e-6)
            assert _phasor(row, "EPR_fault", "V") == pytest.approx(-solution["u"][bus], abs=1e-8 * level + 1e-6)
            assert row["U_E_V"] == row["EPR_fault_V"]
            assert row["EPR_max_V"] == pytest.approx(level, rel=1e-8, abs=1e-6)
            assert abs(solution["u"][row["EPR_max_bus"]]) == pytest.approx(level, rel=1e-8, abs=1e-6)
            if not any(ref.has_electrode(model, other) for other in ref.earthing_group(model, bus)):
                assert (row["Z_E_Ohm"], row["I_E_A"], row["r"]) == (None, None, None)
                continue
            impedance = ref.driving_point_impedance(model, bus)
            assert _phasor(row, "Z_E", "Ohm") == pytest.approx(impedance, rel=1e-8)
            if abs(solution["I_F"]) > 1e-3 and level > 1e-3:
                factor = abs(solution["u"][bus] / impedance / solution["I_F"])
                assert row["r"] == pytest.approx(factor, abs=1e-8 * level / abs(impedance * solution["I_F"]) + 1e-12)
                counted += 1
    return counted


@pytest.mark.parametrize("seed", range(40))
def test_every_location_by_the_reference_solver(seed):
    case = _random_networks.network(seed)
    try:
        sweep = _quiet_sweep(case.network)
    except ValueError as exc:
        assert "No fault location has a solution" in str(exc)
        return
    # The reference solver leaves out a source without a phase conductor to the fault.
    apart = {name for record in sweep.diagnostics if record.code == "SOURCE_WITHOUT_PHASE_PATH"
             for kind, name in record.elements if kind == "bus"}
    _assert_equals_reference(case.network, sweep, [bus for bus in sweep.buses if bus not in apart])


@pytest.mark.parametrize("seed", range(8))
def test_cables_in_one_trench_by_the_reference_solver(seed):
    net = _trench_cases.street(seed)
    net.remove_fault("F1")
    sweep = _quiet_sweep(net)
    assert sweep.buses == list(net.buses)
    assert _assert_equals_reference(net, sweep, sweep.buses) > len(net.buses)


# --------------------------------------------------------------------------
# run_fault
# --------------------------------------------------------------------------


class _Compared(NamedTuple):
    sweep: Optional[gi.FaultSweepResult]
    single: Dict[str, object]  # bus -> Result, or the message of the ValueError


@functools.cache
def _case(seed: int, levels: bool) -> _random_networks.Case:
    return _random_networks.network(seed, levels)


@functools.cache
def _solve_both(seed: int, levels: bool) -> _Compared:
    """The sweep and one ``gi.solve`` per bus; the single faults are named after their bus."""
    net, scalings, level = _case(seed, levels)
    single: Dict[str, object] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            sweep = gi.run_fault_sweep(net, net.buses, scalings=scalings, voltage_level=level)
        except ValueError as exc:
            assert str(exc).startswith("No fault location has a solution.")
            sweep = None
        for bus in net.buses:
            if bus not in net.faults:
                gi.create_fault(name=bus, bus=bus, scalings=scalings, voltage_level=level, network=net)
            try:
                single[bus] = gi.solve(net, bus)
            except ValueError as exc:
                single[bus] = str(exc)
    return _Compared(sweep, single)


def _arrays(table: pl.DataFrame) -> Dict[str, np.ndarray]:
    """The numbers of a table, null as NaN; magnitude and angle of a phasor in one."""
    columns = {name: table[name].to_numpy().astype(float) for name, dtype in table.schema.items() if dtype == pl.Float64}
    for name in ("I_F_A", "EPR_fault_V", "Z_E_Ohm"):
        angle = columns.pop(name.rsplit("_", 1)[0] + "_degree")
        columns[name] = columns[name] * np.exp(1j * np.radians(np.where(np.isnan(angle), 0.0, angle)))
    return columns


def _assert_equal_tables(actual: pl.DataFrame, expected: pl.DataFrame) -> None:
    """Equal up to rounding: 1e-8 of the largest current, of the largest voltage at a location."""
    assert actual.schema == expected.schema
    keys = ["fault_bus", "frequency_Hz", "is_rms"]
    assert actual.select(keys).equals(expected.select(keys))
    for name in ("I_F_degree", "EPR_fault_degree", "Z_E_degree"):
        assert actual[name].is_null().equals(expected[name].is_null()), name
    mine, theirs = _arrays(actual), _arrays(expected)
    largest = expected.select(pl.col("I_F_A", "EPR_max_V").max().over("fault_bus"))
    current, voltage = (np.maximum(largest[name].to_numpy(), 1e-3) * 1e-8 for name in largest.columns)
    impedance = expected.select(pl.col("Z_E_Ohm").min().over("fault_bus")).to_series().to_numpy().astype(float)
    tolerance = {"frequency_Hz": 0.0, "I_F_A": current, "Z_E_Ohm": 1e-8 * np.abs(theirs["Z_E_Ohm"]),
                 "I_E_A": voltage / impedance}
    ratio = mine.pop("r"), theirs.pop("r")
    for name, values in theirs.items():
        undefined = np.isnan(values)
        assert np.array_equal(np.isnan(mine[name]), undefined), name
        assert np.all(np.abs(mine[name] - values)[~undefined] <= np.broadcast_to(
            tolerance.get(name, voltage), values.shape)[~undefined]), name
    # Without a fault current r is 0/0: null, or rounding noise over rounding noise.
    flowing = np.abs(theirs["I_F_A"]) > current
    allowed = (tolerance["I_E_A"] + ratio[1] * current)[flowing] / np.abs(theirs["I_F_A"])[flowing]
    undefined = np.isnan(ratio[1][flowing])
    assert np.array_equal(np.isnan(ratio[0][flowing]), undefined)
    assert np.all(np.abs(ratio[0] - ratio[1])[flowing][~undefined] <= allowed[~undefined])
    # Where all buses are at 0 V up to rounding it does not matter which one is named.
    for name in ("EPR_max", "U_vT_max", "U_transfer_max"):
        differ = np.array(actual[f"{name}_bus"]) != np.array(expected[f"{name}_bus"])
        assert np.all(theirs[f"{name}_V"][differ] <= voltage[differ]), name


@pytest.mark.parametrize("levels", [False, True], ids=["one system", "voltage levels"])
@pytest.mark.parametrize("seed", range(60))
def test_every_location_equals_run_fault(seed, levels):
    sweep, single = _solve_both(seed, levels)
    solved = {bus: result for bus, result in single.items() if not isinstance(result, str)}
    if sweep is None:
        assert not solved
        return
    assert sweep.buses == list(solved)
    net = _case(seed, levels).network
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        expected = pl.concat([_fault_key_figures(net, bus, result) for bus, result in solved.items()])
    _assert_equal_tables(sweep.to_polars(), expected.drop("fault", "n_diagnostics"))

    assert list(sweep.failures) == [bus for bus in single if bus not in solved]
    for bus, reason in sweep.failures.items():
        if "several voltage levels" in reason:  # says what to do about it with other words
            assert "several voltage levels" in single[bus]
        elif net.buses[bus].active:
            assert reason == single[bus].replace(f"fault '{bus}'", "the swept fault locations")
        else:
            assert reason == f"Fault bus '{bus}' is inactive or missing; cannot solve."

    said: Dict[str, Set[str]] = {}
    for record in sweep.diagnostics:
        said.setdefault(record.code, set()).update(name for kind, name in record.elements if kind == "bus")
    assert bool(said.pop("FAULT_LOCATIONS_FAILED", None)) == bool(sweep.failures)
    expected_codes = _codes(solved)
    assert set(said) == set(expected_codes)
    for code in set(said) - {"SCALINGS_INCOMPLETE", "SOURCE_FREQUENCY_GAP"}:  # these name no location
        assert said[code] == expected_codes[code], code


def _codes(solved: Dict[str, gi.Result]) -> Dict[str, Set[str]]:
    """Per diagnostic code the fault buses whose single result has it."""
    codes: Dict[str, Set[str]] = {}
    for bus, result in solved.items():
        for record in result.diagnostics:
            codes.setdefault(record.code, set()).add(bus)
    return codes


def test_the_random_networks_hold_what_they_promise():
    """The comparison above is worth what its networks contain."""
    codes, reasons, sizes = set(), "", []
    for levels in (False, True):
        for seed in range(60):
            _, single = _solve_both(seed, levels)
            solved = {bus: result for bus, result in single.items() if not isinstance(result, str)}
            sizes.append(len(solved))
            codes |= set(_codes(solved))
            reasons += "".join(result for result in single.values() if isinstance(result, str))
    assert codes >= {"SCALINGS_INCOMPLETE", "SOURCE_FREQUENCY_GAP", "PHASE_PROXY", "SOURCE_WITHOUT_PHASE_PATH",
                     "EARTHING_IMPEDANCE_UNDEFINED", FEEDING_BUS, "EARTH_CURRENT_EXCEEDS_FAULT_CURRENT"}
    for part in ("inactive", "several voltage levels", "path to reference earth"):
        assert part in reasons
    assert sum(sizes) > 400


# --------------------------------------------------------------------------
# messages
# --------------------------------------------------------------------------


def _with_voltage_source(net: gi.Network) -> gi.Network:
    gi.create_voltage_source(name="Q", bus="A", voltage=dict.fromkeys(net.frequencies, 11547.0),
                             source_impedance=dict.fromkeys(net.frequencies, 0.5 + 2j), network=net)
    return net


def _incomplete_scalings():
    net = _line(["35 mm2"], [0.5, 5.0], frequencies=(50.0, 250.0))
    return net, dict(scalings={50.0: 1.0}), []


def _source_without_a_frequency():
    net = _line(["35 mm2"], [0.5, 5.0], frequencies=(50.0, 250.0), source=None)
    gi.create_source(name="Q", bus="A", values={50.0: 1000.0}, network=net)
    return net, {}, [("source", "Q")]


def _undeclared_phase_in_a_ring():
    net = _line(["35 mm2", "phase undeclared"], [0.5, 5.0, 2.0])
    gi.create_branch(name="CA", type=BRANCH_TYPES[None]["25 mm2"], from_bus="C", to_bus="A", length=3.0, network=net)
    return net, {}, [("branch", "BC"), ("bus", "A"), ("bus", "B"), ("bus", "C")]


def _undeclared_phase_after_a_voltage_source():
    net = _with_voltage_source(_line(["35 mm2", "phase undeclared", "16 mm2"], [0.5, 5.0, 2.0, 7.0], source=None))
    return net, {}, [("branch", "BC"), ("source", "Q"), ("bus", "C"), ("bus", "D")]


def _open_phase_conductor():
    net = _line(["35 mm2", "open phase conductor", "16 mm2"], [0.5, 5.0, 2.0, 7.0])
    return net, {}, [("source", "Q"), ("bus", "C"), ("bus", "D")]


def _station_without_electrode():
    net = _with_voltage_source(_line(["35 mm2", "no earth wire"], [0.5, 5.0, None], source=None))
    return net, dict(buses=["C"]), [("bus", "C")]


def _inactive_station():
    net = _line(["35 mm2", "16 mm2", "25 mm2"], [0.5, 5.0, 2.0, 7.0])
    net.buses["D"].active = net.branches["CD"].active = False
    return net, dict(buses=["D", "B", "C"]), [("bus", "D")]


@pytest.mark.parametrize("category, code, build", [
    (gi.InputWarning, "SCALINGS_INCOMPLETE", _incomplete_scalings),
    (gi.InputWarning, "SOURCE_FREQUENCY_GAP", _source_without_a_frequency),
    (gi.ModelAssumptionWarning, "PHASE_PROXY", _undeclared_phase_in_a_ring),
    (gi.ModelAssumptionWarning, "PHASE_PROXY", _undeclared_phase_after_a_voltage_source),
    (gi.ModelAssumptionWarning, "SOURCE_WITHOUT_PHASE_PATH", _open_phase_conductor),
    (gi.ModelAssumptionWarning, "EARTHING_IMPEDANCE_UNDEFINED", _station_without_electrode),
    (gi.InputWarning, "FAULT_LOCATIONS_FAILED", _inactive_station),
], ids=lambda value: value.__name__.strip("_") if callable(value) and not isinstance(value, type) else "")
def test_warning_is_raised_once_and_names_the_locations(category, code, build):
    """One warning for all locations, attributed to the line that called the sweep, and the same record in the result."""
    net, arguments, elements = build()
    with pytest.warns(category) as caught:
        sweep = gi.run_fault_sweep(net, **arguments)
    assert [(type(w.message), w.message.code, w.filename) for w in caught] == [(category, code, __file__)]
    records = [record for record in sweep.diagnostics if record.code == code]
    assert [(record.message, record.elements) for record in records] == [(str(caught[0].message), elements)]
    for _, name in elements:
        assert f"'{name}'" in records[0].message


def test_long_lists_of_locations_are_cut_short_in_the_text_only():
    net = _line(["35 mm2"] * 9, [0.5] + [5.0] * 9)
    for name in "CDEFGHIJ":
        net.buses[name].active = False
    for branch in list(net.branches.values())[1:]:
        branch.active = False
    with pytest.warns(gi.InputWarning, match="8 of 10 fault locations .* 'C', 'D', 'E', 'F', 'G' and 3 more"):
        sweep = gi.run_fault_sweep(net, net.buses)
    assert [name for _, name in sweep.diagnostics[0].elements] == list("CDEFGHIJ")


def test_a_fault_at_the_feeding_station_is_explained_without_a_warning():
    sweep = gi.run_fault_sweep(build_minimal())  # a warning would fail the test
    assert [(record.code, record.severity, record.elements) for record in sweep.diagnostics] == [
        (FEEDING_BUS, "info", [("bus", "bus1")])]


def _cable_island(kind: str = "35 mm2", r_b: complex = 5.0) -> gi.Network:
    """Two stations with an isolated neutral: the charging current of the network feeds the fault."""
    net = _line([kind], [0.5, r_b], km=6.0, level=20.0, source=None)
    gi.create_isolated_neutral(name="N", bus="A", voltage_level=20.0, remaining_capacitive_current=30.0, network=net)
    return net


def test_earth_current_above_the_fault_current_is_explained():
    """A coil at A that cancels most of the charging current of the cable: r > 1 at B, as ``run_fault`` has it."""
    net = _line(["35 mm2", "35 mm2"], [0.5, 5.0, 5.0], km=6.0, level=20.0, source=None)
    gi.create_resonant_neutral(name="N", bus="A", voltage_level=20.0, coil_current=30.0, active_residual_current=1.0,
                               remaining_capacitive_current=0.0, network=net)
    sweep = gi.run_fault_sweep(net)
    above = [bus for bus, row in _rows(sweep).items() if row["r"] > 1]
    assert above
    records = [record for record in sweep.diagnostics if record.code == "EARTH_CURRENT_EXCEEDS_FAULT_CURRENT"]
    assert [record.elements for record in records] == [[("bus", bus) for bus in above]]


@pytest.mark.parametrize("r_b", [0.7, 3.0, 3.0 + 0.3j, 4.1 + 0.7j, 9.1])
def test_a_reduction_factor_of_one_is_not_above_one(r_b):
    """
    Behind a line without earth wire r is 1, in floating point now and then 1 + 2e-16.

    ``run_fault`` took that for an earth current above the fault current.
    """
    net = _cable_island("no earth wire", r_b)
    gi.create_fault(name="F", bus="B", network=net)
    result = gi.solve(net, "F")
    assert result.reduction_factor.value[50.0] == pytest.approx(1.0, rel=1e-12)
    for diagnostics in (result.diagnostics, gi.run_fault_sweep(net).diagnostics):
        assert "EARTH_CURRENT_EXCEEDS_FAULT_CURRENT" not in {record.code for record in diagnostics}


# --------------------------------------------------------------------------
# arguments, refused locations
# --------------------------------------------------------------------------


def test_locations_keep_their_order_and_count_once():
    net = build_minimal()
    assert gi.run_fault_sweep(net).buses == list(net.buses)
    assert gi.run_fault_sweep(net, "bus2").buses == ["bus2"]
    some = gi.run_fault_sweep(net, iter(["bus3", "bus1", "bus3"]))
    assert some.buses == ["bus3", "bus1"]
    everything = _rows(gi.run_fault_sweep(net))
    assert _rows(some) == {bus: everything[bus] for bus in some.buses}


def test_inactive_buses_are_no_locations_by_default():
    net = _inactive_station()[0]
    sweep = gi.run_fault_sweep(net)  # a warning would fail the test
    assert (sweep.buses, sweep.failures) == (["A", "B", "C"], {})


def test_refused_locations_are_recorded_or_raised():
    net, arguments, _ = _inactive_station()
    reason = "Fault bus 'D' is inactive or missing; cannot solve."
    with pytest.warns(gi.InputWarning, match="1 of 3 fault locations"):
        sweep = gi.run_fault_sweep(net, **arguments)
    assert (sweep.buses, sweep.failures) == (["B", "C"], {"D": reason})
    assert sweep.to_polars()["fault_bus"].unique(maintain_order=True).to_list() == ["B", "C"]
    with pytest.raises(ValueError) as caught:
        gi.run_fault_sweep(net, **arguments, on_error="raise")
    assert str(caught.value) == f"Fault at bus 'D': {reason}"


def test_voltage_level_settles_which_system_the_faults_are_in():
    """A station that two systems feed: refused without a level, solved for each with it, as ``run_fault`` does."""
    net = _line(["35 mm2", "16 mm2"], [0.5, 5.0, 2.0], level=20.0, source=None)
    gi.create_branch(name="110", type=BRANCH_TYPES[110.0]["35 mm2"], from_bus="A", to_bus="B", length=4.0, network=net)
    gi.create_source(name="Q20", bus="A", values={50.0: 1000.0}, voltage_level=20.0, network=net)
    gi.create_source(name="Q110", bus="A", values={50.0: 5000.0}, voltage_level=110.0, network=net)
    with pytest.warns(gi.InputWarning, match="2 of 3 fault locations"):
        sweep = gi.run_fault_sweep(net)
    assert sweep.buses == ["C"]
    assert all("several voltage levels (20 kV, 110 kV)" in reason for reason in sweep.failures.values())
    for level, current in ((20.0, 1000.0), (110.0, 5000.0)):
        assert _rows(gi.run_fault_sweep(net, ["A", "B"], voltage_level=level))["B"]["I_F_A"] == pytest.approx(current)


@pytest.mark.parametrize("arguments, message", [
    (dict(buses=["bus1", "bus9", "x"]), r"^Network '.*' has no bus 'bus9', 'x'\.$"),
    (dict(buses="bus"), "has no bus 'bus'"),
    (dict(buses=[]), "needs at least one fault location"),
    (dict(on_error="skip"), "on_error must be 'record' or 'raise', got 'skip'"),
])
def test_unusable_arguments_are_refused(arguments, message):
    with pytest.raises(ValueError, match=message):
        gi.run_fault_sweep(build_minimal(), **arguments)


def test_a_network_without_source_is_refused_as_by_run_fault():
    net = _line(["35 mm2"], [0.5, 5.0], source=None)
    gi.create_fault(name="F", bus="B", network=net)
    messages = []
    for solve in (lambda: gi.run_fault_sweep(net), lambda: gi.solve(net, "F")):
        with pytest.raises(ValueError, match="defines no sources") as caught:
            solve()
        messages.append(str(caught.value))
    assert messages[0] == messages[1]


def _two_islands_and_a_source_at_60_hz() -> gi.Network:
    """``A``-``B`` with a proper source, ``C``-``D`` with one whose only value is at 60 Hz."""
    net = _line(["35 mm2", "35 mm2", "35 mm2"], [0.5, 5.0, 2.0, 7.0])
    net.branches["BC"].active = False
    with pytest.warns(gi.InputWarning, match="which are not among the network frequencies"):
        gi.create_source(name="Q2", bus="C", values={60.0: 1000.0}, network=net)
    return net


def test_a_source_without_a_usable_value_refuses_the_faults_it_feeds():
    """As ``run_fault`` does, whatever else speaks against the location."""
    net = _two_islands_and_a_source_at_60_hz()
    with pytest.warns(gi.InputWarning, match="2 of 4 fault locations"):
        sweep = gi.run_fault_sweep(net)
    assert (sweep.buses, list(sweep.failures)) == (["A", "B"], ["C", "D"])
    # Without their electrodes C and D have no reference either; the source comes first.
    for name in "CD":
        net.update_bus(name, type=net.buses[name].type.model_copy(update={"impedance_formula": "nan"}))
        gi.create_fault(name=name, bus=name, network=net)
    with pytest.raises(ValueError) as caught:
        gi.run_fault_sweep(net, ["C", "D"])
    for name in "CD":
        with pytest.raises(ValueError, match="Source 'Q2' .* only at 60 Hz") as single:
            gi.solve(net, name)
        assert str(single.value).replace(f"fault '{name}'", "the swept fault locations") in str(caught.value)


def test_no_solvable_location_raises_with_the_reasons():
    net = _line(["35 mm2", "no earth wire"], [0.5, 5.0, None])
    net.buses["B"].active = False
    with pytest.raises(ValueError) as caught:
        gi.run_fault_sweep(net, net.buses)
    assert str(caught.value).startswith("No fault location has a solution. Fault bus 'B' is inactive")
    assert "no path to reference earth" in str(caught.value)


# --------------------------------------------------------------------------
# the table
# --------------------------------------------------------------------------


def test_schema_is_the_one_of_res_fault_without_the_fault():
    left_out = {"fault", "n_diagnostics"}
    assert list(gi.FAULT_SWEEP_SCHEMA.items()) == [
        (name, dtype) for name, dtype in RES_FAULT_SCHEMA.items() if name not in left_out]
    net = build_minimal()
    table = gi.run_fault_sweep(net).to_polars()
    assert dict(table.schema) == gi.FAULT_SWEEP_SCHEMA
    assert table.height == len(net.buses) * (len(net.frequencies) + 1)
    fault = next(iter(net.faults))
    gi.run_fault(net, fault)
    assert set(net.res_fault(fault).columns) - set(table.columns) == left_out
    empty = gi.FaultSweepResult()
    assert dict(empty.to_polars().schema) == gi.FAULT_SWEEP_SCHEMA
    assert (empty.to_polars().height, str(empty)) == (0, "FaultSweepResult(buses=0, failures=0)")


def test_rms_row_is_the_root_sum_of_squares():
    net = _line(["35 mm2", "16 mm2"], [0.5, 5.0, 2.0], frequencies=(50.0, 150.0, 250.0))
    table = gi.run_fault_sweep(net, scalings={50.0: 1.0, 150.0: 0.3, 250.0: 0.1}).to_polars()
    for name in ("I_F_A", "EPR_fault_V", "U_E_V", "I_E_A"):
        for (bus,), rows in table.group_by("fault_bus"):
            parts = rows.filter(~pl.col("is_rms"))[name]
            assert rows.filter(pl.col("is_rms"))[name][0] == pytest.approx(math.hypot(*parts), rel=1e-12), (name, bus)
    assert table.filter(pl.col("is_rms"))[["r", "Z_E_Ohm", "I_F_degree"]].null_count().row(0) == (3, 3, 3)


def test_rms_row_leaves_out_a_frequency_without_a_value():
    """An electrode behind a capacitor: at 0 Hz there is no Z_E and no I_E, at 50 Hz there are."""
    net = _with_voltage_source(_line(["no earth wire"], [0.5, 5.0], frequencies=(0.0, 50.0), source=None))
    net.update_bus("B", type=gi.BusType(name="capacitor", system_type="station", voltage_level=20.0,
                                        impedance_formula="5 + 1/(j*2*pi*f*1e-3)"))
    with pytest.warns(gi.ModelAssumptionWarning, match="'B'") as caught:
        sweep = gi.run_fault_sweep(net, "B")
    assert [w.message.code for w in caught] == ["EARTHING_IMPEDANCE_UNDEFINED"]
    at_0_hz, at_50_hz, rms = (_rows(sweep, freq)["B"] for freq in (0.0, 50.0, None))
    assert (at_0_hz["Z_E_Ohm"], at_0_hz["Z_E_degree"], at_0_hz["I_E_A"], at_0_hz["r"]) == (None, None, None, None)
    assert at_0_hz["U_E_V"] > 1000 and rms["U_E_V"] == pytest.approx(math.hypot(at_0_hz["U_E_V"], at_50_hz["U_E_V"]))
    assert rms["I_E_A"] == at_50_hz["I_E_A"] > 0


def test_touch_voltage_and_transferred_potential():
    """The largest over the buses that have a factor, per frequency and as RMS -- not always at the bus of the fault."""
    net = _line(["no earth wire", "35 mm2"], [0.5, 5.0, 5.0], frequencies=(50.0, 250.0))
    net.buses["B"].k_touch = {50.0: 0.9, 250.0: 0.1}
    net.buses["C"].k_touch = {50.0: 0.2, 250.0: 0.8}
    net.buses["B"].k_transfer = {50.0: 0.5, 250.0: 0.25}
    potentials = {}
    gi.create_fault(name="F", bus="C", network=net)
    for bus in gi.solve(net, "F").buses:
        potentials[bus.name] = [abs(complex(value.real, value.imag)) for value in bus.uepr_freq.values()]
    b, c = np.array(potentials["B"]), np.array(potentials["C"])
    touch = {"B": b * [0.9, 0.1], "C": c * [0.2, 0.8]}
    sweep = gi.run_fault_sweep(net)
    for column, freq in enumerate((50.0, 250.0)):
        row = _rows(sweep, freq)["C"]
        assert (row["U_vT_max_bus"], row["U_transfer_max_bus"]) == ("BC"[column], "B")
        assert row["U_vT_max_V"] == pytest.approx(touch["BC"[column]][column], rel=1e-9)
        assert row["U_transfer_max_V"] == pytest.approx(b[column] * (0.5, 0.25)[column], rel=1e-9)
    rms = _rows(sweep, None)["C"]
    largest = max(touch, key=lambda name: math.hypot(*touch[name]))
    assert (rms["U_vT_max_bus"], rms["U_transfer_max_bus"]) == (largest, "B")
    assert rms["U_vT_max_V"] == pytest.approx(math.hypot(*touch[largest]), rel=1e-9)
    assert rms["U_transfer_max_V"] == pytest.approx(math.hypot(*(b * [0.5, 0.25])), rel=1e-9)


@pytest.mark.parametrize("preferred, row", [(2, 2), (0, 0), (1, 0), (-1, 0)])
def test_a_tie_names_the_fault_bus_else_the_first(preferred, row):
    """1 + 1e-12 and 1 tie, 0.5 does not."""
    rows, values = largest_per_column(np.array([[1.0], [0.5], [1.0 + 1e-12]]), np.array([preferred]))
    assert (rows.tolist(), values.tolist()) == ([row], [1.0 + 1e-12])


# --------------------------------------------------------------------------
# progress, cancellation, state of the network, effort
# --------------------------------------------------------------------------


def _ring(stations: int, frequencies=(50.0,)) -> gi.Network:
    net = gi.create_network(name="ring", frequencies=list(frequencies))
    names = [f"S{k}" for k in range(stations)]
    electrode = gi.BusType(name="station", system_type="station", voltage_level=20.0, impedance_formula="5.0")
    for name in names:
        gi.create_bus(name=name, type=electrode, network=net)
    for k, name in enumerate(names):
        kind = ("16 mm2", "25 mm2", "35 mm2")[k % 3]
        gi.create_branch(name=f"L{k}", type=BRANCH_TYPES[None][kind], from_bus=name, to_bus=names[(k + 1) % stations],
                         length=0.5, network=net)
    gi.create_source(name="Q", bus="S0", values=dict.fromkeys(net.frequencies, 1000.0), network=net)
    return net


def test_progress_counts_blocks_of_locations():
    calls = []
    gi.run_fault_sweep(_ring(130), progress=lambda *call: calls.append(call))
    assert calls == [(1, 3, "S0 to S63"), (2, 3, "S64 to S127"), (3, 3, "S128 to S129")]
    calls.clear()
    gi.run_fault_sweep(_ring(5), "S3", progress=lambda *call: calls.append(call))
    assert calls == [(1, 1, "S3")]


def test_cancelled_between_two_blocks():
    net = _ring(130)
    before, answers = net.model_dump_json(), iter([False, True])
    with pytest.raises(gi.StudyCancelled) as caught:
        gi.run_fault_sweep(net, should_cancel=lambda: next(answers))
    assert (caught.value.done, caught.value.total) == (1, 3)
    assert net.model_dump_json() == before


@pytest.mark.parametrize("hook", ["progress", "should_cancel"])
def test_hooks_have_to_be_callable(hook):
    with pytest.raises(TypeError, match=hook):
        gi.run_fault_sweep(build_minimal(), **{hook: 1})


def test_blocks_do_not_show_in_the_numbers():
    """150 locations in three blocks, and in one of their own each."""
    net = _ring(150, frequencies=(50.0, 250.0))
    table = gi.run_fault_sweep(net).to_polars()
    for bus in ("S0", "S63", "S64", "S149"):
        alone = gi.run_fault_sweep(net, bus).to_polars()
        _assert_equal_tables(table.filter(pl.col("fault_bus") == bus), alone)


def test_the_network_is_left_alone():
    """Faults and results on it play no part and stay as they are."""
    net = build_minimal()
    clean = gi.run_fault_sweep(net).to_polars()
    gi.create_fault(name="scaled", bus="bus2", scalings={50.0: 0.1}, network=net)
    gi.run_fault(net, "scaled")
    before, results, active = net.model_dump_json(), dict(net.results), net.active_fault
    assert gi.run_fault_sweep(net).to_polars().equals(clean)
    assert (net.model_dump_json(), net.active_fault) == (before, active)
    assert all(net.results[name] is result for name, result in results.items()) and len(net.results) == len(results)


def test_effort_does_not_grow_with_the_number_of_locations(monkeypatch):
    """Two factorisations per frequency, the network with and without phase conductors, for one location or for all."""
    calls = []
    factorise = _fault_ports.splu
    monkeypatch.setattr(_fault_ports, "splu", lambda *args, **kwargs: calls.append(1) or factorise(*args, **kwargs))
    net = _ring(150, frequencies=(50.0, 250.0, 350.0))
    for buses in ("S7", ["S7", "S100"], None):
        calls.clear()
        gi.run_fault_sweep(net, buses)
        assert len(calls) == 6


def test_resonance_at_one_location_leaves_the_others_right():
    """
    Reactances only, and a source whose capacitance cancels them for a fault at C.

    No current solves that; as a stack of small systems the locations of a
    block must not fail together. In floating point C may also come out with
    an absurdly large current instead of none.
    """
    net = gi.create_network(name="resonance", frequencies=[50.0])
    electrode = gi.BusType(name="j", system_type="station", voltage_level=20.0, impedance_formula="j*1.0")
    line = gi.BranchType(name="j", grounding_conductor=False, self_impedance_formula="nan",
                         mutual_impedance_formula="0", phase_impedance_formula="j*1.0*l")
    for name in "ABCD":
        gi.create_bus(name=name, type=electrode, network=net)
    for start, end in ("AB", "BC", "CD"):
        gi.create_branch(name=start + end, type=line, from_bus=start, to_bus=end, length=1.0, network=net)
    gi.create_voltage_source(name="Q", bus="A", voltage={50.0: 1000.0}, source_impedance={50.0: -4j}, network=net)
    sweep = _quiet_sweep(net)
    rows = _rows(sweep)
    for bus, current in {"A": 250.0, "B": 1000.0, "D": 1000.0}.items():
        assert rows[bus]["I_F_A"] == pytest.approx(current, rel=1e-9)
    assert "no finite solution" in sweep.failures["C"] if "C" in sweep.failures else rows["C"]["I_F_A"] > 1e12

# tests/test_bus_response_coupled.py
"""
The response to an electrode where the phase currents follow it.

``bus_response`` describes the network with any electrode at one bus from two
solves without it. On a radial feeder with current sources the phase currents
are given and the earthing network alone decides. The current of a voltage
source closes through the earthing network, and in a ring of different cables
the shield currents act back on the division of the phase current: there the
electrode moves the phase currents, and the response has to come from the
coupled system. Up to 2026.12.0 it kept the phase currents of the electrode
that was installed when it was built. On the feeder below, built with 5 Ohm,
that gave 330 V instead of 207 V for an electrode of 0.2 Ohm.

Every quantity is checked twice, from no electrode to an ideal one: against a
new ``run_fault`` with that electrode installed, and against the independent
coupled solver of ``tests/_reference_mna.py``.
"""

import cmath
import random
import warnings
from pathlib import Path

import pytest

import groundinsight as gi
from tests import _reference_mna as ref
from tests._warning_policy import acknowledge

FREQS = [50.0, 250.0]
LIBRARY = gi.standard_branch_types()
SCREEN_16 = LIBRARY["NA2XS(F)2Y 1x95RM/16 12/20 kV"]
SCREEN_25 = LIBRARY["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
SCREEN_35 = LIBRARY["NA2XS(F)2Y 1x500RM/35 12/20 kV"]
#: Interrupts the shields: no earth wire.
LINE = LIBRARY["70-AL1/11-ST1A 10 kV overhead line, no earth wire"]
#: Its phase conductor is open: only shield and soil join a source beyond it to the fault.
OPEN_25 = SCREEN_25.model_copy(update={"name": "25 mm2, conductor open", "phase_impedance_formula": "nan"})
#: Ohm; ``None`` for no electrode. The low one is the infeed.
STATIONS = {"S": 0.2, "A": 5.0, "F": 5.0, "R": 5.0}
#: Name: branches as (from, to, type, km), buses with a voltage source, buses
#: with a current source.
NETWORKS = {
    "feeder": (
        [("S", "A", SCREEN_25, 2.0), ("A", "F", SCREEN_25, 2.0), ("F", "R", SCREEN_25, 2.0)], ["S"], []),
    "feeder behind a line": (
        [("S", "A", LINE, 2.0), ("A", "F", SCREEN_16, 2.0), ("F", "R", SCREEN_35, 2.0)], ["S"], []),
    "feeder with two infeeds": (
        [("S", "A", SCREEN_16, 2.0), ("A", "F", SCREEN_25, 1.0), ("F", "R", SCREEN_35, 3.0)], ["S", "R"], []),
    "ring of three cables": (
        [("S", "A", SCREEN_16, 1.0), ("A", "F", SCREEN_25, 2.0), ("F", "R", SCREEN_35, 3.0),
         ("R", "S", SCREEN_35, 1.5)], [], ["S"]),
    "ring with a line": (
        [("S", "A", SCREEN_25, 1.0), ("A", "F", SCREEN_25, 2.0), ("F", "R", SCREEN_25, 3.0),
         ("R", "S", LINE, 1.5)], [], ["S"]),
    "feeder with an open conductor": (
        [("S", "A", SCREEN_16, 2.0), ("A", "F", OPEN_25, 2.0), ("F", "R", SCREEN_35, 2.0)], ["S"], []),
    "infeeds on both sides of an open conductor": (
        [("S", "A", SCREEN_16, 2.0), ("A", "F", OPEN_25, 2.0), ("F", "R", SCREEN_35, 2.0)], ["S", "R"], ["A"]),
    "ring with both sources": (
        [("S", "A", SCREEN_16, 1.0), ("A", "F", SCREEN_25, 2.0), ("F", "R", SCREEN_35, 3.0),
         ("R", "S", LINE, 1.5)], ["S"], ["A"]),
}
pytestmark = acknowledge("SOURCE_WITHOUT_PHASE_PATH")  # the open conductors
ELECTRODES = [None, 1e-3, 0.2, 5.0, 50.0, 3.0 + 4.0j, 2.0 - 5.0j, 1e4]
TOL = 1e-9


def _network(branches, voltage_at, current_at, stations=STATIONS, *, fault="F", amperes=1000.0):
    """The unsolved network; ``amperes`` is the 250 Hz current of a current source."""
    net = gi.create_network(name="network", frequencies=FREQS)
    for name, z in stations.items():
        formula = "nan" if z is None else f"({complex(z).real!r})+({complex(z).imag!r})*j"
        kind = gi.BusType(name=name, system_type="station", voltage_level=20.0, impedance_formula=formula)
        gi.create_bus(name=name, type=kind, network=net)
    for number, (start, end, kind, km) in enumerate(branches):
        gi.create_branch(name=f"L{number}", type=kind, from_bus=start, to_bus=end, length=km, network=net)
    for number, bus in enumerate(voltage_at):
        gi.create_voltage_source(
            name=f"V{number}", bus=bus, voltage={50.0: 11547.0, 250.0: 300.0 + 40.0j * number},
            source_impedance={f: (0.5 + 0.1 * number) + (2.0 + number) * 1j * f / 50.0 for f in FREQS}, network=net)
    for number, bus in enumerate(current_at):
        gi.create_source(name=f"I{number}", bus=bus, values={50.0: 1000.0, 250.0: amperes}, network=net)
    gi.create_fault(name="fault", bus=fault, network=net)
    return net


def _response(net, bus):
    gi.run_fault(net, "fault")
    return gi.bus_response(net, fault="fault", bus=bus)


def _by_run(net, f):
    """Potentials, fault current and earthing impedance of ``run_fault``."""
    result = gi.run_fault(net, "fault")
    earthing = result.reduction_factor
    potentials = {bus.name: complex(bus.uepr_freq[f]) for bus in result.buses}
    return potentials, -complex(earthing.i_fault[f]), complex(earthing.z_earthing[f])


def _by_reference(net, f):
    """The same from the independent solver, in the sign frame of the package."""
    data = ref.reference_network(net, f, "fault")
    for branch in data["branches"].values():
        loop = branch["zm"] ** 2 / branch["zs"] if branch["gc"] else 0.0
        branch["zpp"] = branch["zp"] + loop
    solution = ref.solve_coupled(data)
    potentials = {bus: -u for bus, u in solution["u"].items()}
    return potentials, -solution["I_F"], ref.driving_point_impedance(data, data["fault_bus"])


@pytest.mark.parametrize("expected", [_by_run, _by_reference], ids=["run", "reference"])
@pytest.mark.parametrize("bus", ["F", "S", "A"])
@pytest.mark.parametrize("name", NETWORKS)
def test_the_response_is_the_network_with_that_electrode(name, bus, expected):
    """At the fault, at the infeed and at a station between them: potentials
    at every bus, fault current, electrode current, earthing impedance and
    reduction factor for every electrode, from a response built with 5 Ohm
    (0.2 Ohm at the infeed)."""
    response = _response(_network(*NETWORKS[name]), bus)
    for z in ELECTRODES:
        if z is None and (name, bus) == ("feeder behind a line", "S"):
            continue  # no fault current: test_an_infeed_whose_electrode_is_the_only_earth_return
        net = _network(*NETWORKS[name], {**STATIONS, bus: z})
        frame = response.evaluate(z)
        for row in frame.iter_rows(named=True):
            f = row["frequency_Hz"]
            potentials, i_fault, z_earthing = expected(net, f)
            assert ref.max_relative_deviation(response.voltages(z, f), potentials) <= TOL, (z, f)
            assert response.fault_current(z, f) == pytest.approx(i_fault, rel=TOL), (z, f)
            assert response.fault_driving_point(z, f) == pytest.approx(z_earthing, rel=TOL), (z, f)
            i_electrode = 0.0 if z is None else abs(potentials[bus] / z)
            assert row["I_electrode_A"] == pytest.approx(i_electrode, rel=TOL), (z, f)
            r = abs(potentials["F"] / z_earthing / i_fault)
            assert row["r"] == pytest.approx(r, rel=TOL), (z, f)


def test_the_feeder_of_the_changelog():
    """0.2, 5 (installed) and 50 Ohm at the fault; 2026.12.0 gave 330, 1717
    and 1931 V."""
    frame = _response(_network(*NETWORKS["feeder"]), "F").sweep([0.2, 5.0, 50.0]).filter(frequency_Hz=50.0)
    assert frame["EPR_V"].to_list() == pytest.approx([207.1, 1716.5, 2196.5], abs=0.05)


@pytest.mark.parametrize("bus", ["F", "S", "A"])
@pytest.mark.parametrize("name", NETWORKS)
def test_the_ideal_electrode_is_the_limit(name, bus):
    """Zero Ohm against the independent solver with 1 nOhm: its potentials,
    the current into it, the fault current and r = |I_E| / |I_F|. At the
    fault bus U_E and Z_E both vanish; I_E is the electrode current there."""
    response = _response(_network(*NETWORKS[name]), bus)
    net = _network(*NETWORKS[name], {**STATIONS, bus: 1e-9})
    for row in response.evaluate(0.0).iter_rows(named=True):
        f = row["frequency_Hz"]
        potentials, i_fault, z_earthing = _by_reference(net, f)
        assert abs(response.voltages(0.0, f)[bus]) <= 1e-9
        assert ref.max_relative_deviation(response.voltages(0.0, f), potentials, abs(i_fault)) <= 1e-8
        assert response.fault_current(0.0, f) == pytest.approx(i_fault, rel=1e-7)
        assert row["I_electrode_A"] == pytest.approx(abs(potentials[bus] / 1e-9), rel=1e-7)
        i_earth = potentials["F"] / (1e-9 if bus == "F" else z_earthing)
        assert row["r"] == pytest.approx(abs(i_earth / i_fault), rel=1e-7)


@pytest.mark.parametrize("seed", range(12))
def test_random_networks(seed):
    """Trees of cables with up to three loops, closed by cables or lines, one
    to three sources of either kind and complex electrodes."""
    rng = random.Random(seed)
    names = [f"B{number}" for number in range(rng.randint(4, 8))]
    stations = {name: 10 ** rng.uniform(-1, 1.5) * cmath.exp(1j * rng.uniform(-0.5, 0.5)) for name in names}
    cables = [SCREEN_16, SCREEN_25, SCREEN_35]
    branches = [(rng.choice(names[:end]), names[end], rng.choice(cables), rng.uniform(0.3, 5.0))
                for end in range(1, len(names))]
    branches += [(*rng.sample(names, 2), rng.choice([*cables, LINE]), rng.uniform(0.3, 5.0))
                 for _ in range(seed % 4)]
    voltage_at = rng.choices(names, k=rng.randint(0, 2))
    current_at = rng.choices(names, k=rng.randint(0 if voltage_at else 1, 1))
    fault, bus = rng.choice(names), rng.choice(names)

    response = _response(_network(branches, voltage_at, current_at, stations, fault=fault), bus)
    for z in (None, 10 ** rng.uniform(-3, 0), 10 ** rng.uniform(0, 3) * cmath.exp(1j * rng.uniform(-1.5, 1.5))):
        net = _network(branches, voltage_at, current_at, {**stations, bus: z}, fault=fault)
        for f in FREQS:
            potentials, i_fault, z_earthing = _by_run(net, f)
            scale = max(1e-6, *map(abs, potentials.values()))
            assert ref.max_relative_deviation(response.voltages(z, f), potentials, scale) <= TOL, (z, f)
            assert response.fault_current(z, f) == pytest.approx(i_fault, rel=TOL), (z, f)
            assert response.fault_driving_point(z, f) == pytest.approx(z_earthing, rel=TOL), (z, f)


@pytest.mark.parametrize("name", ["feeder", "ring with both sources"])
def test_the_response_does_not_depend_on_the_installed_electrode(name):
    """Built with an ideal-like, a usual and no electrode at the fault."""
    built = [_response(_network(*NETWORKS[name], {**STATIONS, "F": z}), "F") for z in (1e-3, 5.0, None)]
    for f in FREQS:
        for response in built[1:]:
            assert response.z_network[f] == pytest.approx(built[0].z_network[f], rel=TOL)
            assert response.i_fault_open[f] == pytest.approx(built[0].i_fault_open[f], rel=TOL)
            assert response.i_fault_column[f] == pytest.approx(built[0].i_fault_column[f], rel=TOL)
            assert ref.max_relative_deviation(response.u_open[f], built[0].u_open[f]) <= TOL
            assert ref.max_relative_deviation(response.z_column[f], built[0].z_column[f]) <= TOL


def test_when_the_electrode_of_the_fault_moves_r():
    """r of the fault bus: constant where the electrode scales all phase
    currents alike (one source, radial), and where the division is fixed; it
    moves where the electrode shifts the division (a ring of different
    routes, two voltage sources). The span is over 0.1 to 100 Ohm at 50 Hz."""
    span = {}
    for name, network in NETWORKS.items():
        response = _response(_network(*network), "F")
        r = response.sweep([0.1, 1.0, 10.0, 100.0]).filter(frequency_Hz=50.0)["r"]
        span[name] = r.max() / r.min() - 1.0
    assert span["feeder"] <= TOL
    assert span["feeder behind a line"] <= TOL
    assert span["feeder with two infeeds"] > 1e-3
    assert span["ring of three cables"] > 1e-3
    assert span["ring with a line"] > 1e-1
    assert span["ring with both sources"] > 1e-1


def test_the_numbers_of_the_explanation_page():
    page = (Path(__file__).parents[1] / "docs/explanation/decomposition.md").read_text(encoding="utf-8")
    response = _response(_network(*NETWORKS["ring with a line"]), "F")
    low, high = response.sweep([0.1, 100.0]).filter(frequency_Hz=50.0)["r"]
    assert f"`r` falls from {low:.3f} to {high:.3f} while" in " ".join(page.split())


def test_an_infeed_whose_electrode_is_the_only_earth_return():
    """The infeed reaches the other stations over a line without earth wire:
    its electrode carries the whole fault current. r and Z_E of the fault bus
    exist whatever that electrode is (2026.12.0: r missing, Z_E not a number);
    without it no current flows and r has no value."""
    response = _response(_network(*NETWORKS["feeder behind a line"]), "S")
    for f in FREQS:
        assert response.z_bus_open[f] == complex("inf")
        _, _, z_earthing = _by_reference(_network(*NETWORKS["feeder behind a line"]), f)
        assert response.fault_driving_point(7.0, f) == pytest.approx(z_earthing, rel=TOL)
        assert response.fault_current(None, f) == 0.0
    assert response.evaluate(None)["r"].to_list() == [None, None]
    assert response.evaluate(None)["I_electrode_A"].to_list() == [0.0, 0.0]


@pytest.mark.filterwarnings("ignore:.*so the earthing impedance Z_E .* reported as None:groundinsight.ModelAssumptionWarning")
def test_a_fault_side_with_one_electrode():
    """The faulted station stands alone behind the line: all of the fault
    current takes its electrode (r = 1, Z_E = Z_B), and without it Z_E does
    not exist and nothing flows."""
    branches = [("S", "A", SCREEN_25, 2.0), ("A", "F", LINE, 3.0)]
    stations = {name: STATIONS[name] for name in ("S", "A", "F")}
    response = _response(_network(branches, ["S"], [], stations), "F")
    for z in (0.0, 0.5, 20.0):
        frame = response.evaluate(z)
        assert frame["r"].to_list() == pytest.approx([1.0, 1.0], rel=TOL)
        assert frame["Z_G_Ohm"].to_list() == pytest.approx([z, z], rel=TOL)
    frame = response.evaluate(None)
    assert frame["r"].to_list() == frame["Z_G_Ohm"].to_list() == [None, None]
    assert response.fault_current(None, 50.0) == 0.0


def test_two_transformers_at_the_infeed():
    """Two voltage sources on one bus. Taken out of the matrix one by one,
    their loop closures left 1e-17 S between infeed and fault, which counted
    as a shield: ``run_fault`` reported Z_E = 1e17 Ohm for a fault side
    without electrode, and Z_G of the response was off by the electrode
    itself."""
    branches = [("S", "A", SCREEN_25, 2.0), ("A", "F", LINE, 3.0)]
    stations = {name: STATIONS[name] for name in ("S", "A", "F")}
    net = _network(branches, ["S", "S"], [], {**stations, "F": None})
    with pytest.warns(gi.ModelAssumptionWarning, match="earthing impedance Z_E"):
        result = gi.run_fault(net, "fault")
    assert result.reduction_factor.z_earthing == {50.0: None, 250.0: None}
    assert result.reduction_factor.value == {50.0: None, 250.0: None}

    response = _response(_network(branches, ["S", "S"], [], stations), "F")
    for z in (2.0, 5.0, 20.0):
        assert response.evaluate(z)["Z_G_Ohm"].to_list() == pytest.approx([z, z], rel=TOL)


def test_a_frequency_without_current_has_the_same_impedances():
    """No excitation at 250 Hz: the ring still has its driving point there."""
    fed = _response(_network(*NETWORKS["ring with a line"]), "F")
    idle = _response(_network(*NETWORKS["ring with a line"], amperes=0.0), "F")
    assert idle.z_network[250.0] == pytest.approx(fed.z_network[250.0], rel=TOL)
    assert set(idle.voltages(2.0, 250.0).values()) == {0.0}
    row = idle.evaluate(2.0).filter(frequency_Hz=250.0).row(0, named=True)
    assert row["r"] is None and row["Z_G_Ohm"] == pytest.approx(fed.evaluate(2.0)["Z_G_Ohm"][1], rel=TOL)


@pytest.mark.filterwarnings("ignore:.*the Thevenin source\\(s\\) .* feed the fault while:groundinsight.ModelAssumptionWarning")
@pytest.mark.parametrize("bus", ["F", "S", "A"])
def test_the_path_mode_keeps_its_phase_currents(bus):
    """The deprecated mode couples a voltage source with its Norton current,
    whatever the electrode: its response is a new run in that mode."""
    def solved(z):
        net = _network(*NETWORKS["feeder"], {**STATIONS, bus: z})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            gi.run_fault(net, "fault", phase_current_mode="paths")
        return net

    response = gi.bus_response(solved(5.0), fault="fault", bus=bus)
    for z in (0.2, 50.0):
        result = solved(z).results["fault"]
        for f in FREQS:
            potentials = {b.name: complex(b.uepr_freq[f]) for b in result.buses}
            assert ref.max_relative_deviation(response.voltages(z, f), potentials) <= TOL
            assert response.fault_current(z, f) == pytest.approx(-complex(result.reduction_factor.i_fault[f]), rel=TOL)
        assert response.evaluate(z)["r"].to_list() == pytest.approx(
            list(result.reduction_factor.value.values()), rel=TOL)

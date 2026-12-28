# tests/test_program_comparison.py
"""
The stationary solver against programs that others wrote.

Four comparisons, from the same equations to a larger model:

* **The same network in ngspice and OpenDSS.** Earth potentials, shield and
  phase currents, fault current, earthing impedance and reduction factor of
  ``run_fault`` against two programs that solve the same coupled circuit: the
  structural networks of ``test_audit_pass19_physics``, random networks from
  the types of the library, random networks along a trench, and a ring at the
  limits of its electrodes and lengths.
* **The earthing impedance in pandapower**, as the short-circuit impedance of
  the network of shields and electrodes.
* **The transient solvers and ngspice in the time domain**, for a fault
  current that is given and for one that a voltage source drives.
* **The full three-phase network in OpenDSS**, with healthy phases,
  distributed capacitances and neutral-point elements instead of the
  assumptions of the model, for one earth fault and for a double one. Here the
  two differ, and the documentation page "Comparison with ngspice and OpenDSS"
  says by how much; its numbers are recomputed here.

ngspice and OpenDSS are no part of the dev group (see the Poetry group
``programs``). Without them their tests are skipped; ``GI_PROGRAMS_GATE=1``,
set by the CI job ``programs``, turns a missing program into a failure.
"""

from __future__ import annotations

import functools
import itertools
import math
import os
import random
import re
import runpy
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

import numpy as np
import pytest

import groundinsight as gi
from groundinsight.library import MV_CABLES, OVERHEAD_LINES, MvCableData, overhead_line_type
from tests import _external_solvers as ext
from tests import _reference_mna as ref
from tests import test_audit_pass19_physics as physics
from tests._trench_cases import CABLES, OVERHEAD, TYPES, add_station, street

DOCS = Path(__file__).resolve().parents[1] / "docs"
PAGE = DOCS / "explanation" / "program-comparison.md"
GUIDE = DOCS / "howto" / "cross-country-fault.md"

GATE = os.environ.get("GI_PROGRAMS_GATE", "").strip().lower() not in ("", "0", "false", "no")

#: Relative deviation allowed per program; the largest found are 4e-11 (cables of
#: 0.1 m) and 6e-10. OpenDSS reads the angle of a source in degrees and converts
#: it with 180/pi rounded to ten digits, which alone is an error of up to 2e-10.
TOLERANCE = {"ngspice": 1e-9, "OpenDSS": 1e-8}

FREQUENCIES = (50.0, 150.0, 250.0, 350.0)
RANDOM_NETWORKS = 40

#: An overhead line whose earth wire continues the screens; ``OVERHEAD`` has none.
EARTH_WIRE = "243-AL1/39-ST1A 110 kV overhead line, earth wire 44-AL1/32-ST1A"


def _need(program: str) -> None:
    """Skip the test without ``program``, or fail it where the gate is set."""
    if ext.installed(program):
        return
    if GATE:
        pytest.fail(f"GI_PROGRAMS_GATE is set, but {program} is not installed")
    pytest.skip(f"{program} is not installed")


@pytest.fixture(params=sorted(ext.SOLVERS))
def program(request) -> str:
    """Each of the two programs, where it is installed."""
    _need(request.param)
    return request.param


# ---------------------------------------------------------------------------
# networks
# ---------------------------------------------------------------------------


def library_network(seed: int) -> gi.Network:
    """
    A random network from the types of the library, to be solved for fault ``"F1"``.

    Three to ten stations on a tree with up to three branches more (rings,
    parallel cables). A branch is a cable, a run of two cables with different
    screens and a joint without electrode between them, an overhead line without
    earth wire, or one with earth wire. One or two sources, current or Thevenin,
    feed the fault; the second one may sit on the faulted station.
    """
    rnd = random.Random(seed)
    net = gi.create_network(name=f"library {seed}", frequencies=list(FREQUENCIES))
    stations = [f"S{k}" for k in range(rnd.randint(3, 10))]
    for name in stations:
        add_station(net, name, complex(round(10 ** rnd.uniform(-1, 2), 4), round(10 ** rnd.uniform(-3, 0), 4)))
    pairs = [(rnd.choice(stations[:k]), stations[k]) for k in range(1, len(stations))]
    pairs += [tuple(rnd.sample(stations, 2)) for _ in range(rnd.randint(0, 3))]
    for k, (a, b) in enumerate(pairs):
        kind = rnd.choice(["cable", "cable", "two cables", "no earth wire", "earth wire"])
        names = {"cable": [rnd.choice(CABLES)], "two cables": rnd.sample(CABLES, 2),
                 "no earth wire": [OVERHEAD], "earth wire": [EARTH_WIRE]}[kind]
        if kind == "two cables":
            add_station(net, f"joint {k}", None)
        ends = [a, b] if len(names) == 1 else [a, f"joint {k}", b]
        for part, name in enumerate(names):
            gi.create_branch(name=f"L{k}.{part}", type=TYPES[name], from_bus=ends[part], to_bus=ends[part + 1],
                             length=round(10 ** rnd.uniform(-1.5, 1.3), 3), network=net)
    source, fault = rnd.sample(stations, 2)
    for k, bus in enumerate([source] + ([rnd.choice(stations)] if rnd.random() < 0.5 else [])):
        if rnd.random() < 0.5:
            values = {f: complex(rnd.uniform(-900, 900), rnd.uniform(-900, 900)) * 50 / f for f in FREQUENCIES}
            gi.create_source(name=f"Q{k}", bus=bus, values=values, network=net)
        else:
            r, x = rnd.uniform(0.1, 5), rnd.uniform(1, 15)
            gi.create_voltage_source(
                name=f"Q{k}", bus=bus, network=net, voltage={f: 11547.0 * (50 / f) ** 2 for f in FREQUENCIES},
                source_impedance={f: complex(r, x * f / 50) for f in FREQUENCIES})
    gi.create_fault(name="F1", bus=fault, network=net)
    return net


def ring_at_a_limit(substation: float, faulted: float, km: float) -> gi.Network:
    """
    A ring of three cables with 16, 25 and 35 mm2 of screen, fault at ``B``.

    Parameters
    ----------
    substation, faulted : float
        Resistance of the electrode at the infeed ``A`` and at ``B``, Ohm.
    km : float
        Length of every cable.
    """
    net = gi.create_network(name="limit", frequencies=[50.0])
    for name, resistance in (("A", substation), ("B", faulted), ("C", 5.0)):
        add_station(net, name, complex(resistance, 0.0))
    for name, (a, b), cable in zip(("K1", "K2", "K3"), ("AB", "BC", "CA"), CABLES[:2] + CABLES[3:], strict=True):
        gi.create_branch(name=name, type=TYPES[cable], from_bus=a, to_bus=b, length=km, network=net)
    gi.create_source(name="Q", bus="A", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F1", bus="B", network=net)
    return net


#: Electrode at the infeed, electrode at the fault (Ohm), length of a cable (km). "None" is 1 MOhm:
#: an electrode that is not there, while the two others keep the network at a finite potential.
LIMITS = {
    "typical": (0.2, 2.0, 1.0),
    "ideal electrode at the fault": (0.2, 1e-6, 1.0),
    "no electrode at the fault": (0.2, 1e6, 1.0),
    "ideal electrode at the infeed": (1e-6, 2.0, 1.0),
    "no electrode at the infeed": (1e6, 2.0, 1.0),
    "stations side by side": (0.2, 2.0, 1e-4),
    "stations 200 km apart": (0.2, 2.0, 200.0),
}


# ---------------------------------------------------------------------------
# the same network in ngspice and OpenDSS
# ---------------------------------------------------------------------------


def deviations(net: gi.Network, result: gi.Result, frequency: float, program: str) -> Dict[str, float]:
    """
    Relative deviation of ``run_fault`` from a program at one frequency.

    Vectors are compared by their largest difference over the largest
    potential, or over the largest conductor current: shields that carry
    nothing, because overhead lines cut the earthing network apart, have no
    magnitude of their own. The program finds the earthing impedance by a
    calculation of its own (1 A into the earthing of the faulted station), and
    its reduction factor is ``|U_E / (Z_E I_F)|`` from its own quantities.
    """
    model = ref.package_model(ref.reference_network(net, frequency, "F1"))
    other = ext.SOLVERS[program](model, frequency)
    impedance = ext.measured_earthing_impedance(model, frequency, program)
    factor = result.reduction_factor
    phase = net.electrical_network.phase_currents[frequency]
    mine = {
        # the package counts the current into the earthing as negative (Conventions, "Signs")
        "u": {bus.name: -complex(bus.uepr_freq[frequency]) for bus in result.buses},
        "I_s": {branch.name: complex(branch.i_s_freq[frequency]) for branch in result.branches},
        "I_p": {name: complex(phase.get(name, 0j)) for name in net.branches},
    }
    largest = max(abs(current) for current in (*other["I_s"].values(), *other["I_p"].values()))
    found = {"u": ref.max_relative_deviation(mine["u"], other["u"])}
    for name in ("I_s", "I_p"):
        found[name] = ref.max_relative_deviation(mine[name], other[name], scale=largest)
    found["I_F"] = abs(complex(factor.i_fault[frequency]) / other["I_F"] - 1)
    found["Z_E"] = abs(complex(factor.z_earthing[frequency]) / impedance - 1)
    r = abs(other["u"][model["fault_bus"]] / (impedance * other["I_F"]))
    found["r"] = abs(factor.value[frequency] - r) / max(r, 1e-3)
    return found


def assert_same(net: gi.Network, program: str) -> None:
    """Every compared quantity agrees with ``program`` at every frequency of ``net``."""
    result = physics.solve(net)
    for frequency in net.frequencies:
        found = deviations(net, result, frequency, program)
        assert max(found.values()) <= TOLERANCE[program], (net.name, frequency, found)


@pytest.mark.parametrize("case", sorted(physics.STRUCTURAL_CASES))
def test_structural_networks(case, program):
    """Chains, rings, meshes, open ends, two sources, inactive elements, 0 to 250 Hz."""
    assert_same(physics.build(physics.STRUCTURAL_CASES[case], case), program)


@pytest.mark.parametrize("seed", range(RANDOM_NETWORKS))
def test_random_networks_from_the_library(seed, program):
    """Cables with 16, 25 and 35 mm2 screens and overhead lines with and without earth wire, 50 to 350 Hz."""
    assert_same(library_network(seed), program)


@pytest.mark.parametrize("seed", range(RANDOM_NETWORKS))
def test_random_networks_along_a_trench(seed, program):
    """Up to nine branches that couple with each other, in both directions, 0 to 350 Hz.

    The impedances between them do not come from the package but from the
    reference solver's own reading of the trench (``_reference_mna.trench_mutuals``).
    """
    assert_same(street(seed), program)


@pytest.mark.parametrize("case", LIMITS)
def test_limits_of_electrodes_and_lengths(case, program):
    """Agreement does not end where an electrode or a length becomes extreme."""
    assert_same(ring_at_a_limit(*LIMITS[case]), program)


def test_one_percent_on_one_coupling_is_noticed(program):
    """The comparison can fail: 1 % on the mutual impedance of one cable exceeds the tolerance by far."""
    net = ring_at_a_limit(*LIMITS["typical"])
    result = physics.solve(net)
    net.branches["K1"].mutual_impedance[50.0] = net.branches["K1"].mutual_impedance[50.0] * 1.01
    assert deviations(net, result, 50.0, program)["u"] > 1e-3


# ---------------------------------------------------------------------------
# the earthing impedance in pandapower
# ---------------------------------------------------------------------------


EARTHING_NETWORKS = {case: lambda case=case: physics.build(physics.STRUCTURAL_CASES[case], case)
                     for case in physics.STRUCTURAL_CASES}
EARTHING_NETWORKS |= {f"library {seed}": lambda seed=seed: library_network(seed) for seed in range(10)}


@pytest.mark.parametrize("case", EARTHING_NETWORKS)
def test_the_earthing_impedance_is_a_short_circuit_impedance_of_pandapower(case):
    """``Z_E`` of the faulted station from an IEC 60909 calculation on the shields and electrodes."""
    pytest.importorskip("pandapower")
    net = EARTHING_NETWORKS[case]()
    result = physics.solve(net)
    frequency = net.frequencies[-1]
    model = ref.package_model(ref.reference_network(net, frequency, "F1"))
    expected = ext.pandapower_impedances(model, frequency)[model["fault_bus"]]
    assert abs(complex(result.reduction_factor.z_earthing[frequency]) / expected - 1) <= 1e-10


# ---------------------------------------------------------------------------
# the full three-phase network in OpenDSS
# ---------------------------------------------------------------------------

F, VOLTAGE = 50.0, 20e3

#: The data-sheet rows behind the types, from which OpenDSS gets every conductor of a line.
ROWS = {row.designation: row for row in MV_CABLES} | {
    overhead_line_type(row).name: row for row in OVERHEAD_LINES if row.earthing_conductor is None}

Section = Tuple[str, str, float, str]


class ThreePhase(NamedTuple):
    """One fault in the full network and in the model: ``(OpenDSS, groundinsight)`` and the potentials."""

    i_f: Tuple[float, float]
    u_e: Tuple[float, float]
    r: Tuple[float, float]
    largest: float  # largest difference of a station potential over the largest potential

    @property
    def off(self) -> float:
        """Relative deviation of the reduction factor of the model."""
        return self.r[1] / self.r[0] - 1


def charging_current(sections: List[Section]) -> float:
    """Charging current of all sections with one conductor earthed, A."""
    farads = sum((TYPES[name].c_shield_nf_per_km or TYPES[name].c_earth_nf_per_km) * 1e-9 * km
                 for _, _, km, name in sections)
    return math.sqrt(3) * 2 * math.pi * F * farads * VOLTAGE


def neutral_elements(neutral: str, charging: float) -> Optional[Dict[str, float]]:
    """
    ``R`` and ``X`` in Ohm between the neutral of the infeed and its earthing.

    Parameters
    ----------
    neutral : {"isolated", "resonant", "low impedance"}
        The coil carries 105 % of the charging current with 3 % losses, the
        resistor has 11 Ohm.
    charging : float
        Charging current of the network in A.
    """
    to_neutral = VOLTAGE / math.sqrt(3)
    return {
        "isolated": None, "low impedance": {"R": 11.0},
        "resonant": {"X": to_neutral / (1.05 * charging), "R": to_neutral / (0.03 * charging)},
    }[neutral]


def three_phase(electrodes: Dict[str, complex], sections: List[Section], fault: str,
                neutral: str = "low impedance", **options) -> ThreePhase:
    """
    One earth fault in the full three-phase network and in groundinsight.

    Parameters
    ----------
    electrodes : dict of str to complex
        Stations and their electrodes in Ohm, the infeed first.
    sections : list of tuple
        ``(from, to, km, name of the type)``.
    fault : str
        Faulted station.
    neutral : {"isolated", "resonant", "low impedance"}
        Neutral of the infeed, see :func:`neutral_elements`. The current of
        the resistor is an input of groundinsight and is taken from OpenDSS.
    **options
        ``capacitance`` and ``healthy_loops`` of ``solve_three_phase``.
    """
    charging = charging_current(sections)
    full = ext.solve_three_phase(electrodes, [(a, b, km, ROWS[name]) for a, b, km, name in sections], fault,
                                 neutral=neutral_elements(neutral, charging), voltage=VOLTAGE, frequency=F, **options)

    net = gi.create_network(name=neutral, frequencies=[F])
    for name, impedance in electrodes.items():
        add_station(net, name, complex(impedance))
    for k, (a, b, km, name) in enumerate(sections):
        gi.create_branch(name=f"L{k}", type=TYPES[name], from_bus=a, to_bus=b, length=km, network=net)
    gi.create_fault(name="F1", bus=fault, network=net)
    at_infeed = dict(name="neutral", bus=next(iter(electrodes)), network=net)
    if not options.get("capacitance", True):
        gi.create_source(**at_infeed, values={F: -full["I_N"]})
    elif neutral == "isolated":
        gi.create_isolated_neutral(**at_infeed, voltage_level=20.0)
    elif neutral == "resonant":
        gi.create_resonant_neutral(**at_infeed, voltage_level=20.0, coil_current=1.05 * charging,
                                   active_residual_current=0.03 * charging)
    else:
        gi.create_low_impedance_neutral(**at_infeed, voltage_level=20.0, current=-full["I_N"])
    result = physics.solve(net)
    factor = result.reduction_factor
    i_f, u_e = abs(full["I_F"]), abs(full["u"][fault])
    top = max(abs(potential) for potential in full["u"].values())
    return ThreePhase(
        i_f=(i_f, abs(complex(factor.i_fault[F]))), u_e=(u_e, abs(complex(factor.u_earthing[F]))),
        r=(u_e / abs(complex(factor.z_earthing[F])) / i_f, factor.value[F]),
        largest=max(abs(-complex(bus.uepr_freq[F]) - full["u"][bus.name]) for bus in result.buses) / top,
    )


def random_ring(seed: int, cables: Tuple[str, ...], overhead: bool = False) -> tuple:
    """A ring of three to eight stations (0.5 to 10 Ohm) and sections of 0.5 to 5 km, faulted away from the infeed."""
    rnd = random.Random(seed)
    stations = ["UW"] + [f"S{k}" for k in range(1, rnd.randint(3, 8))]
    electrodes = {name: complex(round(10 ** rnd.uniform(-0.3, 1.0), 3)) for name in stations}
    electrodes["UW"] = 0.3 + 0.1j
    names = [OVERHEAD if overhead and rnd.random() < 0.3 else rnd.choice(cables) for _ in stations]
    if overhead and OVERHEAD not in names:
        names[rnd.randrange(len(names))] = OVERHEAD
    sections = [(stations[k - 1], stations[k], round(rnd.uniform(0.5, 5.0), 2), names[k]) for k in range(1, len(names))]
    sections.append((stations[-1], "UW", round(rnd.uniform(0.5, 5.0), 2), names[0]))
    return electrodes, sections, rnd.choice(stations[1:])


def _rows(columns: int) -> List[List[str]]:
    """The cells of every table row of the page with that many columns, without header and rule."""
    lines = re.findall(r"^\|(.+)\|$", PAGE.read_text(encoding="utf-8"), re.M)
    cells = [[cell.strip() for cell in line.split("|")] for line in lines]
    return [row for row in cells if len(row) == columns and any(re.match(r"[−\d]", cell) for cell in row[1:])]


def _as_shown(cell: str, *values: float) -> bool:
    """Whether a cell shows ``values``, rounded to the digits it has."""
    shown = re.findall(r"-?\d+(?:\.\d+)?", cell.replace("−", "-"))
    digits = [len(number.partition(".")[2]) for number in shown]
    return len(shown) == len(values) and all(
        abs(float(number) - value) <= 0.5001 * 10.0**-places
        for number, places, value in zip(shown, digits, values, strict=True))


C16, C25, _, C35 = CABLES
FEEDER = [("UW", "S1", 3.0, C25), ("S1", "S2", 3.0, C25), ("S2", "S3", 4.0, C25)]
RING = [("UW", "S1", 2.0, C16), ("S1", "S2", 1.5, C25), ("S2", "S3", 2.5, C35), ("S3", "S4", 1.0, C16),
        ("S4", "UW", 3.0, C35)]


def _overhead_from_s1_to_s2(sections: List[Section]) -> List[Section]:
    """The same network with an overhead line without earth wire between S1 and S2."""
    return [(a, b, km, OVERHEAD if (a, b) == ("S1", "S2") else name) for a, b, km, name in sections]


THREE_PHASE_NETWORKS = {
    "feeder": ({"UW": 0.5, "S1": 2.0, "S2": 2.0, "S3": 2.0}, FEEDER, "S3"),
    "ring": ({"UW": 0.3 + 0.1j, "S1": 2.0, "S2": 3.0, "S3": 1.5, "S4": 4.0}, RING, "S2"),
}
THREE_PHASE_NETWORKS |= {
    f"{name} with overhead section": (electrodes, _overhead_from_s1_to_s2(sections), fault)
    for name, (electrodes, sections, fault) in THREE_PHASE_NETWORKS.items()}


@pytest.mark.parametrize("row", _rows(6), ids=lambda row: f"{row[0]}, {row[1]}")
def test_the_table_of_the_three_phase_network(row):
    """Fault current, earth potential rise, reduction factor and potentials of the full network and the model."""
    _need("OpenDSS")
    name, neutral, i_f, u_e, r, largest = row
    found = three_phase(*THREE_PHASE_NETWORKS[name], neutral)
    assert _as_shown(i_f, *found.i_f), found
    assert _as_shown(u_e, *found.u_e), found
    assert _as_shown(r, *found.r), found
    assert _as_shown(largest, 100 * found.largest), found


def test_the_table_names_every_network_with_every_neutral():
    neutrals = ("isolated", "resonant", "low impedance")
    assert {(row[0], row[1]) for row in _rows(6)} == {(n, k) for n in THREE_PHASE_NETWORKS for k in neutrals}


#: The rings of the second table, in its order.
RINGS = {
    "one cable, 150/25 mm²": dict(cables=(C25,)),
    "conductors of 95 to 240 mm², screens of 25 mm²": dict(
        cables=("NA2XS(F)2Y 1x95RM/25 12/20 kV", C25, "NA2XS(F)2Y 1x240RM/25 12/20 kV")),
    "screens of 16, 25 and 35 mm²": dict(cables=(C16, C25, C35)),
    "cables and lines without earth wire": dict(cables=(C16, C25, C35), overhead=True),
}


@pytest.mark.parametrize("kind", RINGS)
def test_the_table_of_the_random_rings(kind):
    """The healthy phases move the reduction factor where the sections differ in ``Z_m/Z_s``, and only they do."""
    _need("OpenDSS")
    shown = {row[0]: row[1:] for row in _rows(5)}
    assert set(shown) == set(RINGS)
    most, extremes, potentials, without = shown[kind]
    rings = [random_ring(seed, **RINGS[kind]) for seed in range(100)]
    full = [three_phase(*ring) for ring in rings]
    off = [100 * found.off for found in full]
    assert _as_shown(most, *np.percentile(off, [5, 95])), np.percentile(off, [5, 95])
    assert _as_shown(extremes, min(off), max(off)), (min(off), max(off))
    assert _as_shown(potentials, 100 * max(found.largest for found in full))
    quiet = [100 * three_phase(*ring, capacitance=False, healthy_loops=False).off for ring in rings]
    assert _as_shown(without, min(quiet), max(quiet)), (min(quiet), max(quiet))


# ---------------------------------------------------------------------------
# a cross-country fault in the full three-phase network
# ---------------------------------------------------------------------------


class DoubleFault(NamedTuple):
    """A cross-country fault in the full network and in the model, each ``(OpenDSS, groundinsight)``."""

    i: Tuple[float, float]
    first: Tuple[float, float]  # earth potential rise there
    second: Tuple[float, float]
    density: Dict[str, Tuple[float, float]]  # A/mm2 per cable: its most loaded screen, the bundle of the type


@functools.cache
def double_faults(neutral: str = "isolated", further_feeders: int = 0) -> Dict[Tuple[str, str], DoubleFault]:
    """
    Every pair of locations of the how-to "Cross-country fault", by its script and by OpenDSS.

    Parameters
    ----------
    neutral : {"isolated", "resonant"}
        Neutral in the full network, see :func:`neutral_elements`.
    further_feeders : int
        Feeders of 15 km of cable and three stations that are added to the
        network of the how-to for their charging current.

    Returns
    -------
    dict
        :class:`DoubleFault` by ``(first, second)``.
    """
    guide = runpy.run_path(str(DOCS / "snippets" / "cross_country_fault.py"))
    net, stations = guide["net"], list(guide["net"].buses)
    sections = [(a, b, km, name) for a, b, km, name, _ in guide["SECTIONS"]]
    for feeder in range(further_feeders):
        for k in range(3):
            a, b = f"C{feeder}.{k}" if k else "UW", f"C{feeder}.{k + 1}"
            gi.create_bus(name=b, type=net.buses["A1"].type, network=net)
            gi.create_branch(name=f"{a}-{b}", type=TYPES[C25], from_bus=a, to_bus=b, length=5.0, network=net)
            sections.append((a, b, 5.0, C25))
    network = ({bus.name: complex(bus.impedance[F]) for bus in net.buses.values()},
               [(a, b, km, ROWS[name]) for a, b, km, name in sections])
    given = dict(voltage=guide["E"], infeed_impedance=guide["Z_Q"],
                 neutral=neutral_elements(neutral, charging_current(sections)))
    found = {}
    for first, second in itertools.permutations(stations, 2):
        full = ext.solve_three_phase(*network, first, second_fault=second, **given)
        current = guide["solve"](first, second)["I_F_A"]
        rise = {bus.name: abs(complex(bus.uepr_freq[F])) for bus in net.results["first"].buses}
        screens = {branch.name: abs(complex(branch.i_s_freq[F])) for branch in net.results["first"].branches}
        density = {}
        for (a, b, _, row), currents in zip(network[1], full["I"], strict=True):
            name = f"{a}-{b}"
            if isinstance(row, MvCableData):
                density[name] = (max(map(abs, currents[3:])) / row.screen_cross_section_mm2,
                                 screens[name] / net.branches[name].type.cross_section_mm2)
        found[first, second] = DoubleFault(
            (abs(full["I_F"]), current), *((abs(full["u"][bus]), rise[bus]) for bus in (first, second)), density)
    return found


def _off(values: Tuple[float, float]) -> float:
    """Deviation of ``groundinsight`` in percent."""
    return 100 * (values[1] / values[0] - 1)


def _flat(path: Path) -> str:
    """The text of a page on one line."""
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def test_the_table_of_the_cross_country_fault():
    """Current and earth potential rise at both locations, and the extremes over all pairs."""
    _need("OpenDSS")
    found = double_faults()
    rows = [row for row in _rows(4) if re.fullmatch(r"\w+ and \w+", row[0])]
    assert len(rows) == 4
    for places, *cells in rows:
        pair = found[tuple(places.split(" and "))]
        for cell, values in zip(cells, (pair.i, pair.first, pair.second), strict=True):
            assert _as_shown(cell, *values), (places, values)
    assert len(found) == 42
    current = max(abs(_off(pair.i)) for pair in found.values())
    rise = max(abs(_off(values)) for pair in found.values() for values in (pair.first, pair.second))
    assert f"Over all 42 pairs of stations the current differs by up to {current:.1f} %" in _flat(PAGE)
    assert f"$U_\\text{{E}}$ at the two locations by up to {rise:.1f} %" in _flat(PAGE)
    assert current < 0.3 and rise < 0.8
    assert "current agrees within 0.3 %, and $U_E$ at both locations within 0.8 %" in _flat(GUIDE)


def test_the_single_screen_of_a_cross_country_fault():
    """Per mm2 the most loaded screen of a cable carries less than its type assumes, over all pairs."""
    _need("OpenDSS")
    pairs = double_faults().values()
    share = []
    for cable in next(iter(pairs)).density:
        single, bundle = (max(pair.density[cable][k] for pair in pairs) for k in (0, 1))
        share.append(100 * (1 - single / bundle))
    assert f"per mm² it carries {min(share):.0f} to {max(share):.0f} % less than the type assumes" in _flat(GUIDE)


@pytest.mark.parametrize("neutral, stated", [
    ("resonant", "by up to 4 % if the neutral is resonant-earthed"), ("isolated", "by up to 14 % if it is isolated")])
def test_the_charging_currents_of_a_larger_network(neutral, stated):
    """The model has no charging currents. With 90 km more of cable that begins to count."""
    _need("OpenDSS")
    largest = max(abs(_off(values)) for pair in double_faults(neutral, further_feeders=6).values()
                  for values in (pair.first, pair.second))
    limit = int(re.findall(r"\d+", stated)[0])
    assert limit - 1 < largest < limit
    assert stated in _flat(GUIDE)


def random_tree(seed: int) -> tuple:
    """Three to nine stations (0.1 to 100 Ohm) on cables and lines without earth wire, and two of them."""
    rnd = random.Random(seed)
    stations = ["UW"] + [f"S{k}" for k in range(1, rnd.randint(3, 9))]
    electrodes = {name: complex(round(10 ** rnd.uniform(-1, 2), 3)) for name in stations}
    sections = [(rnd.choice(stations[:k]), stations[k], round(10 ** rnd.uniform(-1, 1), 3),
                 rnd.choice([C16, C25, C35, OVERHEAD])) for k in range(1, len(stations))]
    return electrodes, sections, *rnd.sample(stations, 2)


@pytest.mark.parametrize("seed", range(RANDOM_NETWORKS))
def test_one_source_and_one_fault_replace_the_two_faults(seed):
    """
    With the current of the full network the model gives its potentials.

    On the way that leads to both locations the two faulted conductors cancel,
    whatever the screens and electrodes are. The charging currents are left out.
    """
    _need("OpenDSS")
    electrodes, sections, first, second = random_tree(seed)
    full = ext.solve_three_phase(electrodes, [(a, b, km, ROWS[name]) for a, b, km, name in sections], first,
                                 second_fault=second, infeed_impedance=0.1 + 1j, capacitance=False)
    net = gi.create_network(name=f"tree {seed}", frequencies=[F])
    for name, impedance in electrodes.items():
        add_station(net, name, impedance)
    for k, (a, b, km, name) in enumerate(sections):
        gi.create_branch(name=f"L{k}", type=TYPES[name], from_bus=a, to_bus=b, length=km, network=net)
    gi.create_source(name="second", bus=second, values={F: full["I_F"]}, network=net)
    gi.create_fault(name="F1", bus=first, network=net)
    mine = {bus.name: -complex(bus.uepr_freq[F]) for bus in physics.solve(net).buses}
    assert ref.max_relative_deviation(mine, full["u"]) < 1e-6


# ---------------------------------------------------------------------------
# the transient solvers and ngspice in the time domain
# ---------------------------------------------------------------------------

#: Illustrative 50 Hz impedances in Ohm/km: phase conductor, shield, coupling.
CABLE_A = {"pp": 0.27 + 0.75j, "ss": 0.29 + 0.60j, "ps": 0.05 + 0.60j}
CABLE_B = {"pp": 0.11 + 0.71j, "ss": 0.22 + 0.58j, "ps": 0.05 + 0.58j}
LINE = {"pp": 0.36 + 0.72j}

#: Resistance of the electrodes in Ohm.
TIME_DOMAIN_ELECTRODES = {"UW": 0.5, "S1": 2.0, "S2": 5.0, "S3": 2.0}
#: Faulted station and sections with their length in km.
TIME_DOMAIN = {
    "feeder": ("S3", [("UW", "S1", 3.0, CABLE_A), ("S1", "S2", 2.0, CABLE_B), ("S2", "S3", 4.0, CABLE_A)]),
    "ring of two cable types": ("S2", [("UW", "S1", 3.0, CABLE_A), ("S1", "S2", 2.0, CABLE_B),
                                       ("S2", "S3", 4.0, CABLE_A), ("S3", "UW", 6.0, CABLE_B)]),
    "ring with an overhead section": ("S2", [("UW", "S1", 3.0, CABLE_A), ("S1", "S2", 2.0, LINE),
                                             ("S2", "S3", 4.0, CABLE_A), ("S3", "UW", 6.0, CABLE_B)]),
}


class InTime(NamedTuple):
    """One comparison in time: the waveform is Python as well as SPICE, in ``time``."""

    solver: str
    wave: str
    t_end: float
    allowed: float
    source_impedance: Optional[complex] = None


OMEGA = 2 * math.pi * F
IN_TIME = {
    # 1000 A with a full DC offset, which the inductances of a ring divide and not its impedances
    "given current": InTime(
        "state_space", f"{math.sqrt(2) * 1000!r} * (exp(-time / 0.045) - cos({OMEGA!r} * time))", 0.2, 1e-5),
    # 11.5 kV from a zero crossing: the whole loop decides how the current rises, settles and divides
    "voltage source": InTime(
        "state_space", f"{math.sqrt(2) * 11547!r} * sin({OMEGA!r} * time)", 0.2, 1e-5, source_impedance=0.5 + 2j),
    # a pulse that dies out in the window, as the FFT needs it; 20 us cut off a little of its spectrum
    "given pulse": InTime(
        "fft", f"{math.sqrt(2) * 1000!r} * exp(-time / 0.02) * sin({OMEGA!r} * time)", 0.4, 2e-4),
}


def time_domain_network(name: str, source_impedance: Optional[complex]) -> gi.Network:
    """
    A network of ``TIME_DOMAIN`` whose types hold what ngspice gets.

    The phase conductors are given to the package by ``Z_red(f)``, which
    contains the frequency-independent resistances and inductances of ngspice.
    """
    def per_km(z: complex) -> str:
        return f"({z.real!r} + j*{z.imag!r}*f/50)"

    fault, sections = TIME_DOMAIN[name]
    net = gi.create_network(name=name, frequencies=[F])
    for station, resistance in TIME_DOMAIN_ELECTRODES.items():
        gi.create_bus(name=station, network=net, type=gi.BusType(
            name=station, system_type="station", voltage_level=20.0, impedance_formula=repr(resistance),
            R_formula=repr(resistance)))
    for k, (a, b, km, z) in enumerate(sections):
        if z is LINE:
            branch_type = gi.BranchType(
                name=f"line {k}", grounding_conductor=False, self_impedance_formula="nan",
                mutual_impedance_formula="0", phase_impedance_formula=f"{per_km(z['pp'])}*l")
        else:
            pp, ss, ps = (per_km(z[key]) for key in ("pp", "ss", "ps"))
            branch_type = gi.BranchType(
                name=f"cable {k}", grounding_conductor=True, self_impedance_formula=f"{ss}*l",
                mutual_impedance_formula=f"{ps}*l", phase_impedance_formula=f"({pp} - {ps}**2/{ss})*l",
                R_self_formula=f"{z['ss'].real!r}*l", L_self_formula=f"{z['ss'].imag / OMEGA!r}*l",
                R_mutual_formula=f"{z['ps'].real!r}*l", M_mutual_formula=f"{z['ps'].imag / OMEGA!r}*l")
        gi.create_branch(name=f"L{k}", type=branch_type, from_bus=a, to_bus=b, length=km, network=net)
    if source_impedance is None:
        gi.create_source(name="Q", bus="UW", values={F: 1000.0}, network=net)
    else:
        gi.create_voltage_source(name="Q", bus="UW", voltage={F: 11547.0}, source_impedance={F: source_impedance},
                                 network=net)
    gi.create_fault(name="F1", bus=fault, network=net)
    return net


@pytest.mark.parametrize("kind", IN_TIME)
@pytest.mark.parametrize("name", TIME_DOMAIN)
def test_the_transient_solvers_follow_ngspice(name, kind):
    """Every station potential at every instant, relative to the largest one.

    Measured 4e-6 for the state-space solver and 1.3e-4 for the FFT solver.
    """
    _need("ngspice")
    solver, wave, t_end, allowed, source_impedance = IN_TIME[kind]
    fault, sections = TIME_DOMAIN[name]
    study = gi.TransientStudy(time_domain_network(name, source_impedance), "F1")
    study.set_source_waveform(
        "Q", lambda t: eval(wave, {"exp": np.exp, "sin": np.sin, "cos": np.cos, "time": t}))
    study.set_observation(buses=list(TIME_DOMAIN_ELECTRODES))
    mine = study.solve(t_end=t_end, dt=2e-5, solver=solver)

    time, potentials = ext.ngspice_transient(
        TIME_DOMAIN_ELECTRODES, [(a, b, {key: z * km for key, z in kinds.items()}) for a, b, km, kinds in sections],
        "UW", fault, wave, t_end, 2e-5, source_impedance)
    instants = np.asarray(mine.time_s)
    difference = max(np.abs(-np.asarray(mine.epr_t[station]) - np.interp(instants, time, values)).max()
                     for station, values in potentials.items())
    assert difference <= allowed * max(np.abs(values).max() for values in potentials.values())


def test_the_page_says_how_closely_the_transient_solvers_follow_ngspice():
    """The bounds of the test above, by solver."""
    allowed = {case.solver: case.allowed for case in IN_TIME.values()}
    assert allowed == {"state_space": 1e-5, "fft": 2e-4}
    text = " ".join(PAGE.read_text(encoding="utf-8").split())
    assert "state-space solver agrees with ngspice to $10^{-5}$ of the peak" in text
    assert "FFT solver to $2 \\cdot 10^{-4}$" in text


# ---------------------------------------------------------------------------
# the example of the page, in the files a reader can run
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def example() -> dict:
    """The names of ``docs/snippets/program_comparison.py`` after a run."""
    return runpy.run_path(str(DOCS / "snippets" / "program_comparison.py"), run_name="docs_snippet")


def _file(suffix: str) -> str:
    """The text of the example in the language of a program."""
    return (DOCS / "snippets" / f"program_comparison{suffix}").read_text(encoding="utf-8")


def test_the_example_files_hold_the_impedances_of_the_cable(example):
    z_pp, z_s, z_m = example["z_pp"], example["z_s"], example["z_m"]
    netlist, script = _file(".cir"), _file(".dss")
    assert f"Rp p1 p2 {z_pp.real:.6f}" in netlist and f"Lp p2 p3 {{{z_pp.imag:.6f}/w}}" in netlist
    assert f"Rs s1 s2 {z_s.real:.6f}" in netlist and f"Ls s2 s3 {{{z_s.imag:.6f}/w}}" in netlist
    assert netlist.count(f" {z_m.real:.6f}\n") == 2
    assert f"K1 Lp Ls {{{z_m.imag:.6f}/sqrt({z_pp.imag:.6f}*{z_s.imag:.6f})}}" in netlist
    assert f"rmatrix=({z_pp.real:.6f} | {z_m.real:.6f} {z_s.real:.6f})" in script
    assert f"xmatrix=({z_pp.imag:.6f} | {z_m.imag:.6f} {z_s.imag:.6f})" in script


def test_the_page_shows_what_the_example_prints(example, capsys):
    runpy.run_path(str(DOCS / "snippets" / "program_comparison.py"), run_name="__main__")
    assert f"```text\n{capsys.readouterr().out}```" in PAGE.read_text(encoding="utf-8")


def test_the_example_files_give_the_values_of_the_page(program, example):
    """The reader's own run of ngspice or OpenDSS returns the potentials and the screen current of the page."""
    if program == "ngspice":
        _, output = ext.run_ngspice(_file(".cir"))
        found = [float(value) for value in re.findall(r"^\S+ = (\S+)$", output, re.M)]
    else:
        lines = [line for line in _file(".dss").splitlines() if not line.startswith("!")]
        voltages = ext.run_opendss(lines)
        found = [abs(voltages["a.2"]), abs(voltages["b.2"]), abs(ext.currents_into("Line.cable")[1])]
    column = {"ngspice": 2, "OpenDSS": 3}[program]
    rows = _rows(4)[:3]  # the other table with four columns is that of the cross-country fault
    assert [row[0] for row in rows] == [r"$U_\text{A}$", r"$U_\text{E}$ at B", "screen current"]
    for row, value, mine in zip(rows, found, (example["u"]["A"], example["u"]["B"], example["i_s"]), strict=True):
        assert _as_shown(row[column], value) and _as_shown(row[1], mine)


def test_other_pages_quote_these_numbers():
    """The sizes on the model page and the page on phase currents are those of this page."""
    largest = {row[0]: max(abs(float(cell)) for cell in re.findall(r"\d+\.\d+", row[2])) for row in _rows(5)}
    cables = math.ceil(largest["screens of 16, 25 and 35 mm²"])
    lines = math.ceil(largest["cables and lines without earth wire"])
    for name in ("theory.md", "phase-currents.md"):
        text = " ".join((PAGE.parent / name).read_text(encoding="utf-8").split())
        assert f"up to {cables} %" in text and f"up to {lines} %" in text and "program-comparison.md#healthy-phases" in text


def test_the_page_counts_the_networks_and_names_the_limits():
    text = " ".join(PAGE.read_text(encoding="utf-8").split())
    total = len(physics.STRUCTURAL_CASES) + 2 * RANDOM_NETWORKS + len(LIMITS)
    assert f"for {total} networks" in text and f"on {len(EARTHING_NETWORKS)} of these networks" in text
    assert f"{len(physics.STRUCTURAL_CASES)} structural networks" in text
    assert f"{RANDOM_NETWORKS} random networks of three to ten stations" in text
    lying = [sum(branch.trench is not None for branch in street(seed).branches.values())
             for seed in range(RANDOM_NETWORKS)]
    assert (min(lying), max(lying)) == (2, 9)
    assert f"{RANDOM_NETWORKS} random networks along one [trench](trench.md) with two to nine branches in it" in text
    exponents = [round(-math.log10(TOLERANCE[name])) for name in ("ngspice", "OpenDSS")]
    assert "agree to $10^{{-{}}}$ with ngspice and to $10^{{-{}}}$ with OpenDSS".format(*exponents) in text

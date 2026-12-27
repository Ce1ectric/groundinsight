# tests/test_decomposition_voltage_sources.py
"""
The cut analysis of a network that voltage sources feed.

``analyze_cuts`` decomposes the earthing network, which is made of electrodes
and shields. In the solved system a voltage source closes its loop with
``1/Z_src`` between its bus and the fault bus. That admittance stands for the
source and the phase conductor and is no way out of the earthing system, so it
must not appear among the directions: the impedances are those of the same
network without any source, whether or not a fault was solved and whichever
was solved last, and the electrode and the shields alone carry the whole fault
current.

Second way: the reference solver ``tests/_reference_mna.py``. It takes the
driving point and the shield currents from a system of its own, in which no
source appears, and the currents of the fault from the full coupled model.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pytest

import groundinsight as gi
from tests import _reference_mna as ref
from tests._warning_policy import acknowledge

TOL = 1e-12
FREQUENCIES = (50.0, 250.0)
EMF = 11547.0

_LIBRARY = gi.standard_branch_types()
CABLE_16 = _LIBRARY["NA2XS(F)2Y 1x95RM/16 12/20 kV"]
CABLE_25 = _LIBRARY["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
CABLE_35 = _LIBRARY["NA2XS(F)2Y 1x500RM/35 12/20 kV"]
#: No earth wire: the shields end at both sides of this section.
OVERHEAD = _LIBRARY["70-AL1/11-ST1A 10 kV overhead line, no earth wire"]
#: Its phase conductor is open: the current of ``S`` returns through shield and soil alone.
OPEN_16 = CABLE_16.model_copy(update={"name": "16 mm2, conductor open", "phase_impedance_formula": "nan"})

#: The faulted station ``F`` between a side towards the infeed at ``S`` and a
#: side with the passive station ``R``: (branch, from, to, type, km).
LAYOUTS = {
    "chain": [("SA", "S", "A", CABLE_16, 2.0), ("AF", "A", "F", CABLE_25, 2.0), ("FR", "F", "R", CABLE_35, 2.0)],
    "ring": [("SA", "S", "A", CABLE_16, 2.0), ("AF", "A", "F", CABLE_25, 2.0), ("FR", "F", "R", CABLE_35, 2.0),
             ("RS", "R", "S", CABLE_25, 3.0)],
    "overhead line": [("SA", "S", "A", OVERHEAD, 4.0), ("AF", "A", "F", CABLE_25, 2.0),
                      ("FR", "F", "R", CABLE_35, 2.0)],
    "open conductor": [("SA", "S", "A", OPEN_16, 2.0), ("AF", "A", "F", CABLE_25, 2.0),
                       ("FR", "F", "R", CABLE_35, 2.0)],
}
pytestmark = acknowledge("SOURCE_WITHOUT_PHASE_PATH")  # the open conductor
CUTS = [gi.Cut(name="left", branches=["AF"]), gi.Cut(name="right", branches=["FR"])]


def _source_impedance(ohm: float) -> dict:
    """An inductive source of ``ohm`` at 50 Hz, X/R = 4."""
    unit = ohm / abs(1 + 4j)
    return {f: complex(unit, 4 * unit * f / 50.0) for f in FREQUENCIES}


def _network(layout="chain", z_src=2.0, second=False, electrodes=None):
    """Four stations; ``z_src=None`` feeds them with a current source."""
    net = gi.create_network(name=layout, frequencies=list(FREQUENCIES))
    for name, ohm in {"S": "0.2", "A": "5", "F": "5", "R": "5", **(electrodes or {})}.items():
        kind = gi.BusType(name=f"rod {name}", system_type="station", voltage_level=20.0, impedance_formula=ohm)
        gi.create_bus(name=name, type=kind, network=net)
    for name, start, end, kind, km in LAYOUTS[layout]:
        gi.create_branch(name=name, type=kind, from_bus=start, to_bus=end, length=km, network=net)
    if z_src is None:
        gi.create_source(name="Q", bus="S", values=dict.fromkeys(FREQUENCIES, 1000.0), network=net)
    else:
        gi.create_voltage_source(name="Q", bus="S", voltage=dict.fromkeys(FREQUENCIES, EMF),
                                 source_impedance=_source_impedance(z_src), network=net)
    if second:
        gi.create_voltage_source(name="Q2", bus="R", voltage=dict.fromkeys(FREQUENCIES, EMF),
                                 source_impedance=_source_impedance(5.0), network=net)
    for bus in ("F", "A"):
        gi.create_fault(name=bus, bus=bus, network=net)
    return net


def _reference_impedances(net, frequency):
    """``Z_E`` and the impedance of both sides, from the system without sources."""
    model = ref.reference_network(net, frequency, "F")
    matrix, rhs, buses = ref.driving_point_system(model, "F")
    x = np.linalg.solve(matrix, rhs)
    shields = ref._shield_branches(model, {bus: k for k, bus in enumerate(buses)})
    u_fault = complex(x[buses.index("F")])
    leaving = {
        cut.name: x[len(buses) + shields.index(cut.branches[0])]
        * (1 if net.branches[cut.branches[0]].from_bus == "F" else -1)
        for cut in CUTS
    }
    return u_fault, {name: u_fault / complex(current) for name, current in leaving.items()}


def _solved_before(net, state):
    """Bring the network into the state in which the analysis is asked for."""
    if state != "never solved":
        gi.run_fault(net, "F")
    if state == "another fault solved last":
        gi.run_fault(net, "A")
    if state == "electrode changed since":
        net.buses["R"].impedance = dict.fromkeys(FREQUENCIES, gi.ComplexNumber(real=50.0, imag=0.0))


@pytest.mark.parametrize("second", [False, True], ids=["one source", "two sources"])
@pytest.mark.parametrize("layout", sorted(LAYOUTS))
@pytest.mark.parametrize(
    "state", ["never solved", "solved", "another fault solved last", "electrode changed since"])
def test_the_impedances_are_those_of_the_earthing_network(layout, second, state):
    """Driving point and both sides against the reference solver, in every state.

    Taken from the solved system with its loop closures, the driving point of
    the chain was 0.92 Ohm instead of 1.47 Ohm; without a run the sides did
    not add up to it (``identity_residual`` 0.45).
    """
    net = _network(layout, second=second)
    _solved_before(net, state)
    analysis = gi.analyze_cuts(net, fault="F", cuts=CUTS)
    assert set(analysis.z_side) == {"left", "right"}
    for f in FREQUENCIES:
        z_earthing, sides = _reference_impedances(net, f)
        assert analysis.z_driving_point[f] == pytest.approx(z_earthing, rel=TOL)
        for name, expected in sides.items():
            assert analysis.z_side[name][f] == pytest.approx(expected, rel=TOL)
        assert analysis.identity_residual[f] <= TOL


@pytest.mark.parametrize("z_src", [1e-3, 0.2, 2.0, 20.0, 1e3, 1e9])
@pytest.mark.parametrize("layout", ["chain", "ring"])
def test_the_source_does_not_change_the_impedances(layout, z_src):
    """From a stiff infeed to an open one, and a current source: one and the same earthing network."""
    expected = gi.analyze_cuts(_network(layout, z_src=None), fault="F", cuts=CUTS)
    net = _network(layout, z_src=z_src)
    result = gi.run_fault(net, "F")
    found = gi.analyze_cuts(net, fault="F", cuts=CUTS)
    for f in FREQUENCIES:
        assert found.z_driving_point[f] == pytest.approx(expected.z_driving_point[f], rel=TOL)
        assert found.z_driving_point[f] == pytest.approx(result.reduction_factor.z_earthing[f], rel=TOL)
        for name in ("left", "right"):
            assert found.z_side[name][f] == pytest.approx(expected.z_side[name][f], rel=TOL)


@pytest.mark.parametrize("second", [False, True], ids=["one source", "two sources"])
@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_electrode_and_shields_carry_the_whole_fault_current(layout, second):
    """The split at the fault bus against the coupled model of the reference solver."""
    net = _network(layout, second=second)
    gi.run_fault(net, "F")
    analysis = gi.analyze_cuts(net, fault="F", cuts=CUTS)
    for f in FREQUENCIES:
        solution = ref.solve_package(ref.reference_network(net, f, "F"))
        fault_current = abs(solution["I_F"])
        assert abs(analysis.i_fault[f]) == pytest.approx(fault_current, rel=TOL)
        assert abs(analysis.i_local[f]) == pytest.approx(abs(solution["I_a"]["F"]), rel=TOL)
        for cut in CUTS:
            assert abs(analysis.i_shield[cut.name][f]) == pytest.approx(
                abs(solution["I_s"][cut.branches[0]]), rel=TOL)
        carried = analysis.i_local[f] + sum(analysis.i_shield[cut.name][f] for cut in CUTS)
        assert abs(carried) == pytest.approx(fault_current, rel=TOL)
        assert analysis.kcl_residual[f] <= TOL


def test_a_fault_side_without_electrode_has_no_driving_point():
    """No electrode is connected to ``F`` through shields: its side of the
    overhead line reaches remote earth only through the loop of the source,
    which is no way out of the earthing system. ``run_fault`` reports ``Z_E``
    as undefined there, and the cuts say the same instead of 10 to 20 Ohm."""
    floating = {"A": "nan", "F": "nan", "R": "nan"}
    net = _network("overhead line", electrodes=floating)
    before = gi.analyze_cuts(net, fault="F", cuts=CUTS)
    with pytest.warns(gi.ModelAssumptionWarning, match="reported as None"):
        result = gi.run_fault(net, "F")
    after = gi.analyze_cuts(net, fault="F", cuts=CUTS)
    for f in FREQUENCIES:
        assert result.reduction_factor.z_earthing[f] is None
        for analysis in (before, after):
            assert np.isinf(analysis.z_driving_point[f])
            assert np.isinf(analysis.z_side["left"][f]) and np.isinf(analysis.z_side["right"][f])
            assert math.isnan(analysis.identity_residual[f])


def test_a_frequency_without_impedances_is_refused_without_a_run_too():
    """An element without a value at a network frequency would be left out of
    the matrix without a word; ``run_fault`` refuses such a network."""
    net = _network()
    net.frequencies.append(350.0)  # in place, so that nothing is derived again
    with pytest.raises(ValueError, match="carry no impedance there") as refused:
        gi.analyze_cuts(net, fault="F", cuts=CUTS)
    assert "bus 'S' (grounding impedance) at 350 Hz" in str(refused.value)


def test_the_deprecated_mode_shows_that_its_fault_current_does_not_flow():
    """``phase_current_mode="paths"`` reports the Norton current of a voltage
    source. What electrode and shields carry is less, by the current through
    the loop closure, and ``kcl_residual`` is that share."""
    net = _network()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # deprecated mode, THEVENIN_COUPLING
        result = gi.run_fault(net, "F", phase_current_mode="paths")
    analysis = gi.analyze_cuts(net, fault="F", cuts=CUTS)
    potentials = {bus.name: bus.uepr_freq for bus in result.buses}
    for f in FREQUENCIES:
        z_src = _source_impedance(2.0)[f]
        loop_closure = complex(potentials["F"][f] - potentials["S"][f]) / z_src
        assert abs(analysis.i_fault[f]) == pytest.approx(EMF / abs(z_src), rel=TOL)
        assert analysis.kcl_residual[f] == pytest.approx(abs(loop_closure) * abs(z_src) / EMF, rel=1e-9)
    assert analysis.kcl_residual[50.0] > 0.1

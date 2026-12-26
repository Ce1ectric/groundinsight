# tests/test_floating_islands.py

"""
``check_network`` reports a group of stations without earth where ``run_fault`` refuses it.

Stations joined by shields, none of them with an electrode, have no defined
potential, unless a voltage source ties one of them to the fault: its impedance
closes a loop between the two. That holds only for a source that feeds the
fault. The check used to pass over every group with a voltage source and asked
neither which fault it feeds nor whether the fault itself is earthed. On 2242
random cases it said nothing about 201 that ``run_fault`` refuses, and refused
70 that it solves.

Second method: ``gi.run_fault`` itself.
"""

import math
import random
import warnings

import pytest

import groundinsight as gi
from tests.test_open_point import OVERHEAD, network

_ELECTRODES = ("2.0", "nan", "nan", "1/(1/2.0 + 1/(j*2*pi*f*0.01))", "1/(j*2*pi*f*1e-3)")
_SHIELDS = {"cable": "(0.3 + j*0.6*f/50)*l", "no earth wire": "0", "broken shield": "nan"}


def _random_network(seed):
    """Two to six stations, most without an electrode, lines of three kinds,
    some of them switched off, current and voltage sources anywhere, some
    behind an open impedance or on another voltage level, one or two faults."""
    rnd = random.Random(seed)
    frequencies = [0.0, 50.0] if rnd.random() < 0.3 else [50.0]
    net = gi.create_network(name=f"random {seed}", frequencies=frequencies)
    buses = [f"S{k}" for k in range(rnd.randint(2, 6))]
    for bus in buses:
        electrode = rnd.choice(_ELECTRODES)
        gi.create_bus(name=bus, network=net, type=gi.BusType(
            name=electrode, system_type="station", voltage_level=20.0, impedance_formula=electrode))
    for k in range(rnd.randint(1, 7)):
        start, end = rnd.sample(buses, 2)
        kind = rnd.choice(["cable", "cable", "no earth wire", "broken shield"])
        gi.create_branch(name=f"L{k}", from_bus=start, to_bus=end, length=1.0, network=net, type=gi.BranchType(
            name=kind, grounding_conductor=kind != "no earth wire", self_impedance_formula=_SHIELDS[kind],
            mutual_impedance_formula="(0.05 + j*0.3*f/50)*l" if kind == "cable" else "0",
            phase_impedance_formula="(0.2 + j*0.4*f/50)*l"))
        net.branches[f"L{k}"].active = rnd.random() < 0.8
    for k in range(rnd.randint(1, 3)):
        at = dict(name=f"Q{k}", bus=rnd.choice(buses), network=net)
        if rnd.random() < 0.6:
            impedance = rnd.choice([1.0 + 2.0j, 1.0 + 2.0j, complex(math.inf, 0.0)])
            gi.create_voltage_source(voltage=dict.fromkeys(frequencies, 1000.0),
                                     source_impedance=dict.fromkeys(frequencies, impedance), **at)
        else:
            gi.create_source(values=dict.fromkeys(frequencies, 100.0), **at)
        if rnd.random() < 0.15:
            net.sources[f"Q{k}"].voltage_level = 110.0
    for k in range(rnd.randint(1, 2)):
        gi.create_fault(name=f"F{k}", bus=rnd.choice(buses), network=net, voltage_level=rnd.choice([None, None, 20.0]))
    return net


def _refused(net, fault):
    """Whether ``run_fault`` finds buses without a potential."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            gi.run_fault(net, fault)
        except ValueError as error:
            assert str(error).startswith("Singular admittance matrix")
            return True
    return False


def _reports(net, **options):
    return [record for record in gi.check_network(net, **options) if record.code == "FLOATING_ISLAND"]


@pytest.mark.parametrize("block", range(8))
def test_the_check_refuses_what_run_fault_refuses(block):
    """300 networks, every fault on its own."""
    verdicts = [
        (seed, fault, bool(_reports(net, fault=fault)), _refused(net, fault))
        for seed in range(block, 300, 8) for net in [_random_network(seed)] for fault in list(net.faults)
    ]
    assert [verdict for verdict in verdicts if verdict[2] != verdict[3]] == []
    assert {verdict[3] for verdict in verdicts} == {True, False}


@pytest.mark.parametrize("sources", [("Q1", "Q2"), ("Q1",)])
def test_the_side_beyond_an_open_point_needs_an_electrode(sources):
    """A source over there feeds no fault on this side, and ties the other
    side to nothing when the fault lies there itself."""
    net = network(sources=sources, earthed=False)
    (report,) = _reports(net)
    assert report.severity == "error"
    assert report.elements == [("bus", "D"), ("bus", "E"), ("bus", "UW2")]
    assert "at 50, 250 Hz: no bus of the group" in report.message
    assert "so its potential is undefined and the solve fails" in report.message
    assert all(_refused(net, fault) for fault in net.faults)


def test_the_report_names_the_faults_that_fail():
    """A line without an earth wire closes the ring for the phase conductors.
    For a fault at B the source beyond it ties its side to the electrodes on
    this side; for a fault at E it does not."""
    net = network(sources=("Q2",), is_open=False, across=OVERHEAD, earthed=False)
    (report,) = _reports(net)
    assert "and the solve for 'at E' fails" in report.message
    assert [_refused(net, fault) for fault in ("at B", "at E")] == [False, True]
    assert _reports(net, fault="at B") == []
    assert "and the solve fails" in _reports(net, fault="at E")[0].message


def test_without_a_fault_a_voltage_source_has_the_benefit_of_the_doubt():
    """A fault at an earthed station would tie its group to earth. A group
    without a source floats whatever the fault."""
    for sources, reports in ((("Q2",), 0), (("Q1",), 1)):
        net = network(sources=sources, is_open=False, across=OVERHEAD, earthed=False)
        net.faults.clear()
        assert len(_reports(net)) == reports

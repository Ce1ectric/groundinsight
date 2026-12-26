# tests/test_phase_current_distribution.py
"""
Phase-current distribution over rings, meshes and parallel branches.

Background
----------
Until 0.5.0 the phase current per branch was derived by walking the enumerated
source-to-fault paths and giving *every* branch on any path the **full** source
current, scaled by ``Branch.parallel_coefficient``. In a network without cycles
that is exactly right -- there is only one route, so the full current takes it.
As soon as a ring, a mesh or a second parallel cable exists, the same current is
handed out more than once instead of being divided, and the mutual injections it
drives are multiplied with it. For a symmetric ring at the default coefficient of
1.0 the two contributions cancel the source exactly and the whole network solves
to ``EPR = 0 V``, ``r = 0`` and ``Z_G = None`` -- a degenerate result reported
with nothing louder than a log line.

``phase_current_mode="auto"`` -- the default since 0.6.0 -- instead solves a
reduced phase-conductor network per source with the fault bus as reference and
reads the branch currents off that solution, which divides the current the way
the topology and the conductor impedances say it divides.

The tests below pin, in order: that radial networks are unaffected by the change,
that the meshed cases now reproduce the hand-tuned reference, that the result no
longer depends on the order the branches were declared in, that
``phase_impedance_formula`` actually drives the split, and that the legacy mode
is still reachable and still says what it does.
"""

from __future__ import annotations

import logging
import warnings

import pytest

import groundinsight as gi
from groundinsight.models.core_models import BusType, BranchType
from tests import _reference_mna as ref
from tests._warning_policy import acknowledge

#: The ring or parallel-route network of these tests splits its phase current
#: by the proxy (PHASE_PROXY); the tests are about something else.
PROXY_SPLIT = acknowledge("PHASE_PROXY")

#: The legacy paths mode on the ring, with default coefficients, on purpose.
LEGACY_MODE = acknowledge("PARALLEL_COEFFICIENT_DEFAULT", "PHASE_PROXY")


FREQ = [50.0]

# Reference values, computed once on a radial two-branch chain with
# Z_bus = 10 Ohm, Z_self = (0.1 + 0.2j)*l, Z_mutual = (0.05 + 0.1j)*l, l = 1 km
# and I_source = 1000 A at 50 Hz. Z_mutual / Z_self = 0.5 everywhere, so the
# coupling halves every potential and the reduction factor is 0.5 times the
# galvanic share r0 for every topology built from this branch type (r0: the
# reference solver's short circuit of the fault bus without coupling, the
# part of the fault current that does not return through the shields).
EPR_RADIAL = 110.6747
EPR_TWO_ROUTES = 55.6208  # ring: the current divides over two routes
EPR_TWO_PARALLEL_CABLES = 27.8808  # plus a doubled shield admittance
REDUCTION_FACTOR = 0.5


def _galvanic_share(net, fault="F"):
    """``r0`` from the independent reference solver (fault bus held at remote earth)."""
    solution = ref.solve_oneway(ref.reference_network(net, 50.0, fault), with_mutual=False, shorted=True)
    return abs(solution["I_short"]) / abs(solution["I_F"])


def _bus_type() -> BusType:
    return BusType(
        name="bt",
        system_type="MV",
        voltage_level=20.0,
        impedance_formula="10",
    )


def _branch_type(name: str = "brt", phase_formula: str | None = None) -> BranchType:
    return BranchType(
        name=name,
        grounding_conductor=True,
        self_impedance_formula="(0.1+0.2*j)*l",
        mutual_impedance_formula="(0.05+0.1*j)*l",
        phase_impedance_formula=phase_formula,
    )


def _network(branches, buses, *, parallel_coefficient=1.0, branch_types=None):
    """
    Build a network from ``(name, from_bus, to_bus)`` triples.

    ``branch_types`` optionally maps a branch name to its own ``BranchType`` so a
    leg of a ring can be given a different conductor from the other.
    """
    bus_type = _bus_type()
    default_type = _branch_type()
    net = gi.create_network("net", frequencies=FREQ)
    for bus_name in buses:
        net.add_bus(gi.create_bus(bus_name, bus_type, 100.0))
    for branch_name, from_bus, to_bus in branches:
        net.add_branch(
            gi.create_branch(
                branch_name,
                (branch_types or {}).get(branch_name, default_type),
                from_bus,
                to_bus,
                1.0,
                100.0,
                parallel_coefficient=parallel_coefficient,
            )
        )
    return net


def _solve(net, *, fault_bus="F", source_bus="S", **run_kwargs):
    """Run the single fault and return ``(EPR at fault bus, r, Z_G)``."""
    gi.create_fault("F", fault_bus, {50.0: 1.0}, active=True, network=net)
    gi.create_source("SRC", source_bus, {50.0: 1000.0}, network=net)
    gi.run_fault(net, "F", **run_kwargs)
    result = net.results["F"]
    epr = next(b.uepr for b in result.buses if b.name == fault_bus)
    r = (
        list(result.reduction_factor.value.values())[0]
        if result.reduction_factor
        else None
    )
    z_g = (
        list(result.grounding_impedance.value.values())[0]
        if result.grounding_impedance
        else None
    )
    return epr, r, z_g


RADIAL = [("SA", "S", "A"), ("AF", "A", "F")]
RING = [("SA", "S", "A"), ("AF", "A", "F"), ("SB", "S", "B"), ("BF", "B", "F")]
PARALLEL_CABLES = [("C1", "S", "F"), ("C2", "S", "F")]
MESH = [
    ("SA", "S", "A"),
    ("AB", "A", "B"),
    ("BF", "B", "F"),
    ("SB", "S", "B"),
    ("AF", "A", "F"),
]


# --- radial networks are untouched by the change ----------------------------


@pytest.mark.parametrize("mode", ["auto", "paths"])
def test_radial_network_is_identical_in_both_modes(mode):
    """
    Without a cycle there is nothing to divide, so the two modes must agree.

    This is the backwards-compatibility pin: every existing study on a radial
    network keeps its numbers when the default flips to ``"auto"``.
    """
    net = _network(RADIAL, ["S", "A", "F"])
    epr, r, z_g = _solve(net, phase_current_mode=mode)
    assert epr == pytest.approx(EPR_RADIAL, rel=1e-6)
    assert r == pytest.approx(REDUCTION_FACTOR * _galvanic_share(net), rel=1e-9)
    assert z_g is not None


def test_a_dead_end_branch_carries_no_phase_current():
    """A stub hanging off the route is a dead end, not a second route."""
    net = _network(
        RADIAL + [("A_stub", "A", "STUB")], ["S", "A", "F", "STUB"]
    )
    _solve(net)
    phase_currents = net.electrical_network.phase_currents[50.0]
    assert abs(phase_currents["A_stub"]) == pytest.approx(0.0, abs=1e-9)
    assert abs(phase_currents["AF"]) == pytest.approx(1000.0, rel=1e-9)


# --- the meshed cases the old scheme got wrong ------------------------------


@PROXY_SPLIT
def test_symmetric_ring_reproduces_the_hand_tuned_reference():
    """
    The ring is the case that used to collapse.

    ``auto`` must land on exactly the result a user previously had to reach by
    setting ``parallel_coefficient=0.5`` on every branch by hand.
    """
    ring = _network(RING, ["S", "A", "B", "F"])
    auto = _solve(ring)
    hand_tuned = _solve(
        _network(RING, ["S", "A", "B", "F"], parallel_coefficient=0.5),
        phase_current_mode="paths",
    )
    assert auto[0] == pytest.approx(EPR_TWO_ROUTES, rel=1e-6)
    assert auto[0] == pytest.approx(hand_tuned[0], rel=1e-9)
    assert auto[1] == pytest.approx(REDUCTION_FACTOR * _galvanic_share(ring), rel=1e-9)
    assert auto[1] == pytest.approx(hand_tuned[1], rel=1e-9)
    assert complex(auto[2]) == pytest.approx(complex(hand_tuned[2]), rel=1e-9)


@LEGACY_MODE
def test_the_legacy_mode_still_collapses_the_ring():
    """
    The old behaviour is preserved verbatim under ``phase_current_mode="paths"``.

    Pinning the degenerate result is deliberate: studies produced before 0.6.0
    have to stay reproducible, and the collapse is the reason the default moved.
    """
    net = _network(RING, ["S", "A", "B", "F"])
    epr, r, z_g = _solve(net, phase_current_mode="paths")
    assert epr == pytest.approx(0.0, abs=1e-9)
    assert r == pytest.approx(0.0, abs=1e-12)
    # Audit pass 19, decision F4: Z_G is the driving-point impedance of the
    # earthing network at the fault bus -- a property of the electrodes and
    # shields that the collapsed phase split cannot touch (second way: the
    # reference solver). What collapses is U_E, and with it I_E = U_E / Z_E.
    from tests import _reference_mna as ref

    z_reference = ref.driving_point_impedance(
        ref.reference_network(net, 50.0, "F"), "F"
    )
    assert abs(complex(z_g) - z_reference) <= 1e-12 * abs(z_reference)
    assert abs(complex(net.results["F"].reduction_factor.i_earth[50.0])) == pytest.approx(0.0, abs=1e-9)


@PROXY_SPLIT
def test_two_parallel_cables_halve_the_potential_rise():
    """
    Two identical cables between the same two buses: the phase current divides
    and the shield admittance doubles.
    """
    two = _solve(_network(PARALLEL_CABLES, ["S", "F"]))
    one = _solve(_network([("C1", "S", "F")], ["S", "F"]))
    assert two[0] == pytest.approx(EPR_TWO_PARALLEL_CABLES, rel=1e-6)
    assert one[0] == pytest.approx(EPR_TWO_ROUTES, rel=1e-6)
    # Close to half, but not exactly: the bus grounding impedance sits in the
    # loop and does not halve with the cable.
    assert two[0] == pytest.approx(one[0] / 2.0, rel=1e-2)
    assert two[0] < one[0]


@PROXY_SPLIT
def test_the_result_does_not_depend_on_the_branch_declaration_order():
    """
    In the path-based scheme the first path a branch appeared on fixed its
    direction, so a mesh gave a different answer depending on the order the
    branches were declared in -- including a flipped sign on ``Z_G``. The
    phase-network solve has no enumeration order to depend on.
    """
    forward = _solve(_network(MESH, ["S", "A", "B", "F"]))
    reversed_order = _solve(
        _network(list(reversed(MESH)), ["S", "A", "B", "F"])
    )
    assert forward[0] == pytest.approx(reversed_order[0], rel=1e-9)
    assert forward[1] == pytest.approx(reversed_order[1], rel=1e-9)
    assert complex(forward[2]) == pytest.approx(complex(reversed_order[2]), rel=1e-9)


# --- phase_impedance_formula ------------------------------------------------


def test_phase_impedance_formula_drives_the_split():
    """
    A ring whose two legs carry the same shield but different phase conductors
    must divide the current in inverse proportion to the phase impedance.
    """
    low = _branch_type("low_z_phase", phase_formula="(0.05+0.1*j)*l")
    high = _branch_type("high_z_phase", phase_formula="(0.5+1.0*j)*l")
    net = _network(
        RING,
        ["S", "A", "B", "F"],
        branch_types={"SA": low, "AF": low, "SB": high, "BF": high},
    )
    _solve(net)
    phase_currents = net.electrical_network.phase_currents[50.0]
    left = abs(phase_currents["SA"])
    right = abs(phase_currents["SB"])
    assert left + right == pytest.approx(1000.0, rel=1e-9)
    # Ten times the impedance on the right leg -> one tenth of the current.
    assert left / right == pytest.approx(10.0, rel=1e-6)


def test_the_declared_phase_impedance_is_persisted(tmp_path):
    """The new formula and the evaluated table survive a database round-trip."""
    db = tmp_path / "phase.db"
    gi.start_dbsession(str(db))
    try:
        net = _network(
            RADIAL,
            ["S", "A", "F"],
            branch_types={
                "SA": _branch_type("with_phase", phase_formula="(0.05+0.1*j)*l")
            },
        )
        gi.save_network_to_db(net, overwrite=True)
        loaded = gi.load_network_from_db("net")
    finally:
        gi.close_dbsession()

    branch = loaded.branches["SA"]
    assert branch.type.phase_impedance_formula == "(0.05+0.1*j)*l"
    assert branch.phase_impedance is not None
    assert complex(branch.phase_impedance[50.0]) == pytest.approx(
        complex(0.05, 0.1), rel=1e-12
    )
    # A branch whose type declares nothing keeps the field at None rather than
    # inventing an empty dict, so "declared" stays distinguishable from "zero".
    assert loaded.branches["AF"].type.phase_impedance_formula is None
    assert loaded.branches["AF"].phase_impedance is None


def test_the_declared_phase_impedance_survives_json():
    """The Pydantic JSON round-trip carries the new fields too."""
    net = _network(
        RADIAL,
        ["S", "A", "F"],
        branch_types={
            "SA": _branch_type("with_phase", phase_formula="(0.05+0.1*j)*l")
        },
    )
    restored = type(net).model_validate_json(net.model_dump_json())
    assert restored.branches["SA"].type.phase_impedance_formula == "(0.05+0.1*j)*l"
    assert complex(restored.branches["SA"].phase_impedance[50.0]) == pytest.approx(
        complex(0.05, 0.1), rel=1e-12
    )


# --- islands: the failure that used to be swallowed -------------------------


def test_an_island_no_longer_discards_the_whole_source_contribution():
    """
    Deactivating one leg of a ring orphans a bus. The reduced phase system over
    the *whole* index range is then singular, ``np.linalg.solve`` raised, and the
    ``except LinAlgError: continue`` dropped the entire source -- which removed
    all mutual coupling and reported ``r = 1`` with a doubled EPR. Restricting
    the solve to the fault bus's own galvanic component makes the case ordinary.
    """
    net = _network(RING, ["S", "A", "B", "F"])
    net.branches["SB"].active = False
    net.branches["BF"].active = False
    epr, r, _ = _solve(net)
    # What is left is the plain radial chain S-A-F (and the orphaned bus B,
    # which carries no current).
    assert epr == pytest.approx(EPR_RADIAL, rel=1e-6)
    chain = _network(RADIAL, ["S", "A", "F"])
    assert r == pytest.approx(_solve(chain)[1], rel=1e-9)
    assert r == pytest.approx(REDUCTION_FACTOR * _galvanic_share(net), rel=1e-9)


def test_a_source_cut_off_from_the_fault_is_named_not_silently_dropped():
    """
    An intact shield with an interrupted phase conductor.

    The grounding network still connects source and fault, so the pathfinder
    offers the source to the solver, but no phase current can reach the fault
    and therefore no coupling is induced. That is the correct answer -- and it
    is exactly the configuration the old ``except LinAlgError: continue``
    swallowed, so it is now named.
    """
    open_phase = _branch_type("open_phase", phase_formula="nan")
    net = _network(
        RADIAL, ["S", "A", "F"], branch_types={"AF": open_phase}
    )
    # A structured ModelAssumptionWarning since audit pass 19 (PH9), which
    # also says that the source current still enters the earthing system.
    with pytest.warns(gi.ModelAssumptionWarning, match="no phase-conductor connection"):
        epr, r, _ = _solve(net)
    assert "SOURCE_WITHOUT_PHASE_PATH" in [
        d.code for d in net.results["F"].diagnostics
    ]
    # No phase current means no mutual injection: r is the galvanic share
    # alone, because the solution with and without coupling are the same
    # solution.
    assert r == pytest.approx(_galvanic_share(net), rel=1e-9)
    assert epr > 0.0


# --- the proxy warning is scoped to the case where the proxy matters --------


def test_the_proxy_warning_stays_quiet_on_a_radial_network():
    """
    With a current source and without a cycle the proxy cannot influence
    anything, so warning about it would only train the user to ignore the log.

    Since audit pass 19 (PH3) the note is a structured ModelAssumptionWarning
    with code PHASE_PROXY rather than a log line, so the result's diagnostics
    are what is checked; the scope is unchanged.
    """
    net = _network(RADIAL, ["S", "A", "F"])
    _solve(net)
    assert "PHASE_PROXY" not in [d.code for d in net.results["F"].diagnostics]


def test_the_proxy_warning_fires_once_on_a_meshed_network():
    """In a ring the split *is* decided by the impedances, so the proxy is a
    modelling assumption and is announced -- once, not once per frequency."""
    bus_type = _bus_type()
    branch_type = _branch_type()
    net = gi.create_network("net", frequencies=[50.0, 150.0, 250.0])
    for bus_name in ["S", "A", "B", "F"]:
        net.add_bus(gi.create_bus(bus_name, bus_type, 100.0))
    for branch_name, from_bus, to_bus in RING:
        net.add_branch(
            gi.create_branch(branch_name, branch_type, from_bus, to_bus, 1.0, 100.0)
        )
    gi.create_fault("F", "F", {50.0: 1.0, 150.0: 1.0, 250.0: 1.0}, active=True, network=net)
    gi.create_source("SRC", "S", {50.0: 1000.0, 150.0: 100.0, 250.0: 50.0}, network=net)
    # A structured ModelAssumptionWarning since audit pass 19 (PH3), so it is
    # counted on the result rather than in the log.
    with pytest.warns(gi.ModelAssumptionWarning, match="phase_impedance_formula"):
        result = gi.run_fault(net, "F")
    matching = [d for d in result.diagnostics if d.code == "PHASE_PROXY"]
    assert len(matching) == 1


def _fed_by_voltage(branches, *source_buses, fault_bus="F", declared=()):
    """
    The network of ``branches`` at 50 and 250 Hz with one voltage source
    ``Q<bus>`` per bus; the branches in ``declared`` have a phase impedance.
    """
    with_formula = _branch_type("declared", "(0.3+0.4*j)*l")
    buses = dict.fromkeys(bus for _, *ends in branches for bus in ends)
    net = _network(branches, buses, branch_types=dict.fromkeys(declared, with_formula))
    net.frequencies = [50.0, 250.0]
    for bus in source_buses:
        gi.create_voltage_source(
            name=f"Q{bus}", bus=bus, voltage={50.0: 11547.0, 250.0: 100.0},
            source_impedance={50.0: 0.5 + 2j, 250.0: 0.5 + 10j}, network=net)
    gi.create_fault("F1", fault_bus, {50.0: 1.0, 250.0: 1.0}, network=net)
    return net


def _warnings_of_a_run(net):
    """The warnings of ``run_fault`` as its result carries them, each of which was raised once."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = gi.run_fault(net, "F1")
    records = [d for d in result.diagnostics if d.severity == "warning"]
    assert [str(w.message) for w in caught] == [d.message for d in records]
    return records


#: A spur behind the fault; it carries no phase current.
SPUR = ("FB", "F", "B")


def test_a_voltage_source_makes_the_proxy_matter_without_a_cycle():
    """Its current follows from the impedance of the loop, and the phase
    conductors on the way to the fault are part of that loop. Announced once
    for two frequencies, without the spur, which carries none of the current."""
    (record,) = _warnings_of_a_run(_fed_by_voltage([*RADIAL, SPUR], "S"))
    assert (record.code, record.category) == ("PHASE_PROXY", "ModelAssumptionWarning")
    assert record.elements == [("branch", "AF"), ("branch", "SA"), ("source", "QS"), ("fault", "F1")]
    assert "voltage source(s) 'QS'" in record.message and "AF, SA" in record.message
    assert "phase_impedance_formula" in record.message and "gi.create_source" in record.message


def test_only_the_branches_without_a_formula_on_the_way_of_a_source_are_named():
    """Sources on both sides of the fault; ``SA`` and ``FB`` declare the formula."""
    net = _fed_by_voltage([*RADIAL, SPUR, ("BT", "B", "T")], "S", "T", declared=["SA", "FB"])
    (record,) = _warnings_of_a_run(net)
    assert record.elements == [
        ("branch", "AF"), ("branch", "BT"), ("source", "QS"), ("source", "QT"), ("fault", "F1")]


@pytest.mark.parametrize(
    "options",
    [dict(declared=["SA", "AF"]), dict(fault_bus="S")],
    ids=["declared on the way", "fault at the source"],
)
def test_the_proxy_warning_stays_quiet_where_no_loop_uses_the_proxy(options):
    """The spur ``FB`` has no formula either way, and no loop runs over it."""
    assert _warnings_of_a_run(_fed_by_voltage([*RADIAL, SPUR], "S", **options)) == []


def test_in_a_ring_the_note_names_the_voltage_source_as_well():
    """There the proxy decides both the split and the current that is split."""
    (record,) = _warnings_of_a_run(_fed_by_voltage(RING, "S"))
    assert [name for _, name in record.elements] == ["AF", "BF", "SA", "SB", "QS", "F1"]
    assert "at least one cycle" in record.message
    assert "The current of the voltage source(s) 'QS' rests on the same values." in record.message


@pytest.mark.parametrize("declared, amperes", [(True, 3130), (False, 2113)], ids=["declared", "proxy"])
def test_what_the_proxy_does_to_the_current_of_a_voltage_source(declared, amperes):
    """The example of ``docs/explanation/phase-currents.md``: 5 km of cable
    behind 0.5 + 2j Ohm. Second way: the coupled model of the reference solver,
    with the same rule for a branch without the formula."""
    cable = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
    if not declared:
        cable = cable.model_copy(update={"phase_impedance_formula": None})
    net = gi.create_network("feeder", frequencies=FREQ)
    for name, ohm in {"S": "0.2", "F": "2"}.items():
        kind = BusType(name=f"rod {name}", system_type="station", voltage_level=20.0, impedance_formula=ohm)
        gi.create_bus(name, kind, 100.0, network=net)
    gi.create_branch("SF", cable, "S", "F", 5.0, 100.0, network=net)
    gi.create_voltage_source("Q", "S", {50.0: 11547.0}, {50.0: 0.5 + 2j}, network=net)
    gi.create_fault("F1", "F", network=net)
    assert [d.code for d in _warnings_of_a_run(net)] == ([] if declared else ["PHASE_PROXY"])
    fault_current = abs(net.results["F1"].reduction_factor.i_fault[50.0])
    assert round(fault_current) == amperes
    expected = ref.solve_package(ref.reference_network(net, 50.0, "F1"))["I_F"]
    assert fault_current == pytest.approx(abs(expected), rel=1e-12)


# --- mode plumbing ----------------------------------------------------------


def test_an_unknown_mode_is_rejected_by_name():
    net = _network(RADIAL, ["S", "A", "F"])
    gi.create_fault("F", "F", {50.0: 1.0}, active=True, network=net)
    gi.create_source("SRC", "S", {50.0: 1000.0}, network=net)
    with pytest.raises(ValueError, match="phase_current_mode"):
        gi.run_fault(net, "F", phase_current_mode="topology")


@LEGACY_MODE
@pytest.mark.parametrize(
    "legacy_flag, expected_epr",
    [(True, EPR_TWO_ROUTES), (False, 0.0)],
)
def test_the_deprecated_flag_still_wins_when_passed(legacy_flag, expected_epr, caplog):
    """
    ``auto_parallel_coefficients`` keeps its exact meaning so existing call
    sites -- including ``run_outage_study`` -- are unaffected by the new default,
    and passing it says that it is deprecated.
    """
    with (
        caplog.at_level(logging.WARNING, logger="groundinsight"),
        pytest.warns(DeprecationWarning, match="auto_parallel_coefficients"),
    ):
        epr, _, _ = _solve(
            _network(RING, ["S", "A", "B", "F"]),
            auto_parallel_coefficients=legacy_flag,
        )
    assert epr == pytest.approx(expected_epr, abs=1e-4)
    assert any("deprecated" in r.getMessage() for r in caplog.records)

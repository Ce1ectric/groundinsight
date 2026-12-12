# tests/test_audit_pass20_answers.py
"""
Library changes decided after the GUI acceptance test of pass 20.

PH-14: the earth current of a frequency without fault current is 0 A, not
undefined. A branch from a bus to itself is refused. FE-15: the note about
proxied phase impedances names a few branches, not a thousand.
"""

import json
import warnings

import pytest

import groundinsight as gi
from groundinsight.api import EXAMPLES
from groundinsight.models.core_models import ResultReductionFactor

ROD = gi.BusType(name="rod", system_type="Substation", voltage_level=20.0, impedance_formula="rho*0.01 + j*f*0.001")
CABLE = gi.BranchType(
    name="cable", grounding_conductor=True, self_impedance_formula="(0.3 + j*f*0.012)*l",
    mutual_impedance_formula="j*f*0.006*l", phase_impedance_formula="(0.2 + j*f*0.008)*l",
)


def _line(values, scalings=None):
    """Three buses in a row, fed at A, fault F at C."""
    net = gi.create_network(name="line", frequencies=[50.0, 250.0])
    for name in "ABC":
        gi.create_bus(name=name, type=ROD, network=net, specific_earth_resistance=100.0)
    for name, a, b in (("AB", "A", "B"), ("BC", "B", "C")):
        gi.create_branch(name=name, type=CABLE, from_bus=a, to_bus=b, length=1.0, network=net)
    gi.create_source(name="Q", bus="A", values=values, network=net)
    gi.create_fault(name="F", bus="C", scalings=scalings or {50.0: 1.0, 250.0: 1.0}, network=net)
    return net


def _solve(net, fault="F"):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return gi.run_fault(net, fault)


# --- PH-14: I_E at I_F = 0 ----------------------------------------------------


@pytest.mark.parametrize("values, scalings", [
    ({50.0: 1000.0, 250.0: 0.0}, None),
    ({50.0: 1000.0, 250.0: 100.0}, {50.0: 1.0, 250.0: 0.0}),
])
def test_the_earth_current_is_zero_where_no_fault_current_flows(values, scalings):
    net = _line(values, scalings)
    factor = _solve(net).reduction_factor
    assert complex(factor.i_fault[250.0]) == 0
    assert complex(factor.i_earth[250.0]) == 0
    assert factor.value[250.0] is None  # 0/0
    rows = {row["frequency_Hz"]: row for row in net.res_fault("F").to_dicts()}
    assert rows[250.0]["I_E_A"] == 0.0 and rows[250.0]["r"] is None
    # 0 A at 250 Hz adds nothing to the RMS row.
    assert rows[None]["I_E_A"] == pytest.approx(rows[50.0]["I_E_A"], rel=1e-12)
    assert rows[50.0]["I_E_A"] == pytest.approx(
        abs(complex(factor.u_earthing[50.0]) / complex(factor.z_earthing[50.0])), rel=1e-12)


def _stored_record(**fields):
    """A reduction-factor record as 2026.11 wrote it, with one frequency."""
    return {"fault_bus": "C", "value": {50.0: 0.5}, "value_current": {50.0: 0.5},
            "i_fault": {50.0: {"real": 0.0, "imag": 0.0}}, "u_earthing": {50.0: {"real": 0.0, "imag": 0.0}},
            "z_earthing": {50.0: {"real": 2.0, "imag": 0.0}}, **fields}


def test_an_undefined_earthing_impedance_keeps_the_earth_current_undefined():
    factor = ResultReductionFactor.model_validate(_stored_record(z_earthing={50.0: None}))
    assert factor.i_earth[50.0] is None and factor.value[50.0] is None


def test_an_unknown_fault_current_keeps_the_earth_current_undefined():
    factor = ResultReductionFactor.model_validate(_stored_record(i_fault={50.0: None}))
    assert factor.i_earth[50.0] is None and factor.value[50.0] is None


def test_a_stored_record_of_2026_11_is_recomputed_the_same_way():
    factor = _solve(_line({50.0: 1000.0, 250.0: 0.0})).reduction_factor
    record = json.loads(factor.model_dump_json())
    record.update(value_current=record["value"], i_earth={})
    again = ResultReductionFactor.model_validate(record)
    assert again.value[250.0] is None and complex(again.i_earth[250.0]) == 0
    assert again.value[50.0] == pytest.approx(factor.value[50.0], rel=1e-12)


def test_the_examples_keep_their_earth_currents():
    """Where a fault current flows, nothing changes: ``|I_E| = r * |I_F|``."""
    net = EXAMPLES["mv_ring"]()
    _solve(net, "F1")
    for row in net.res_fault("F1").to_dicts():
        if not row["is_rms"] and row["r"] is not None:
            assert row["I_E_A"] == pytest.approx(row["r"] * row["I_F_A"], rel=1e-12)


# --- a branch from a bus to itself ---------------------------------------------


def _self_loop(net):
    """The network with branch BC bent back to B, as a stored file may hold it."""
    payload = json.loads(net.model_dump_json())
    payload["branches"]["BC"]["to_bus"] = "B"
    return gi.Network.model_validate(payload)


def test_create_branch_refuses_a_branch_to_itself():
    net = _line({50.0: 1000.0, 250.0: 0.0})
    with pytest.raises(ValueError, match="Branch 'X'.*bus 'A' to itself"):
        gi.create_branch(name="X", type=CABLE, from_bus="A", to_bus="A", length=1.0, network=net)
    detached = gi.create_branch(name="X", type=CABLE, from_bus="A", to_bus="A", length=1.0)
    with pytest.raises(ValueError, match="to itself"):
        net.add_branch(detached)
    assert set(net.branches) == {"AB", "BC"}


def test_a_change_of_one_end_refuses_a_branch_to_itself():
    net = _line({50.0: 1000.0, 250.0: 0.0})
    before = net.model_dump_json()
    with pytest.raises(ValueError, match="to itself"):
        net.update_branch("BC", to_bus="B")
    with pytest.raises(ValueError, match="to itself.*update_branch"):
        net.branches["BC"].to_bus = "B"
    assert net.model_dump_json() == before
    # Both ends at once: the direction is turned round.
    net.update_branch("BC", from_bus="C", to_bus="B")
    assert (net.branches["BC"].from_bus, net.branches["BC"].to_bus) == ("C", "B")


def test_tables_and_commands_refuse_a_branch_to_itself():
    from groundinsight.api import AddBranch, ProjectSession
    from groundinsight.api.commands import CommandError

    net = _line({50.0: 1000.0, 250.0: 0.0})
    tables = net.to_tables()
    tables["branches"] = tables["branches"].with_columns(to_bus=tables["branches"]["from_bus"])
    with pytest.raises(ValueError, match=r"branches, row 1: .*to itself(.|\n)*branches, row 2: .*to itself"):
        gi.network_from_tables(tables)
    session = ProjectSession(net)
    with pytest.raises(CommandError, match="to itself"):
        session.apply(AddBranch(name="X", type="cable", from_bus="A", to_bus="A", length=1.0))
    assert len(session.table("branches").rows) == 2


def test_a_stored_branch_to_itself_is_read_and_reported():
    """Files written before are still read; the check names the branch, which changes no result."""
    net = _self_loop(_line({50.0: 1000.0, 250.0: 0.0}))
    net.faults["F"].bus = "B"
    records = [d for d in gi.check_network(net, fault="F") if d.code == "BRANCH_SELF_LOOP"]
    assert [(d.severity, d.elements) for d in records] == [("warning", [("branch", "BC"), ("bus", "B")])]
    with_loop = _solve(net)
    net.remove_branch("BC")
    without = _solve(net)
    assert "BRANCH_SELF_LOOP" not in {d.code for d in gi.check_network(net, fault="F")}
    assert {b.name: b.uepr for b in with_loop.buses} == pytest.approx({b.name: b.uepr for b in without.buses})
    # Moving the end repairs it.
    again = _self_loop(_line({50.0: 1000.0, 250.0: 0.0}))
    again.update_branch("BC", length=2.0)
    again.update_branch("BC", to_bus="C")
    assert "BRANCH_SELF_LOOP" not in {d.code for d in gi.check_network(again)}


# --- FE-15: the proxy note ------------------------------------------------------


def _ring(n, broken=()):
    """A ring of n branches without a phase impedance."""
    proxied = CABLE.model_copy(update={"name": "proxied", "phase_impedance_formula": None})
    open_shield = proxied.model_copy(update={
        "name": "open", "self_impedance_formula": "nan", "mutual_impedance_formula": "0"})
    net = gi.create_network(name="ring", frequencies=[50.0])
    for i in range(n):
        gi.create_bus(name=f"b{i:04d}", type=ROD, network=net, specific_earth_resistance=100.0)
    for i in range(n):
        gi.create_branch(name=f"L{i:04d}", type=open_shield if i in broken else proxied, from_bus=f"b{i:04d}",
                         to_bus=f"b{(i + 1) % n:04d}", length=1.0, network=net)
    gi.create_source(name="Q", bus="b0000", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus=f"b{n // 2:04d}", scalings={50.0: 1.0}, network=net)
    return net


def test_the_proxy_note_of_a_large_ring_is_short_and_its_elements_complete():
    with pytest.warns(gi.ModelAssumptionWarning) as record:
        result = gi.run_fault(_ring(200, broken=range(8)), "F")
    note = next(d for d in result.diagnostics if d.code == "PHASE_PROXY")
    assert "200 of the branches" in note.message and "(200 in total)" in note.message
    assert "L0000" in note.message and "L0150" not in note.message and "(8 in total)" in note.message
    assert len(note.message) < 1200
    assert len([name for kind, name in note.elements if kind == "branch"]) == 200
    assert max(len(str(w.message)) for w in record) < 1200


def test_the_proxy_note_of_a_small_ring_names_every_branch():
    with pytest.warns(gi.ModelAssumptionWarning):
        result = gi.run_fault(_ring(4), "F")
    note = next(d for d in result.diagnostics if d.code == "PHASE_PROXY")
    assert "L0000, L0001, L0002, L0003." in note.message and "in total" not in note.message

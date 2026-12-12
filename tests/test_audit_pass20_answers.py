# tests/test_audit_pass20_answers.py
"""
Library changes decided after the GUI acceptance test of pass 20.

PH-14: the earth current of a frequency without fault current is 0 A, not
undefined.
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

# tests/test_formula_division_by_zero.py
"""
A formula that is infinite for every input is refused where it is typed.

``1/0`` used to pass as the formula of a type and failed only when a bus or
a branch was built from it ("Error compiling impedance formula '1/0':
'ComplexInfinity'"). A type that no element can use is no type: the check
moves to the formula itself. A pole at one frequency (``1/(f - 50)``) stays a
matter of the evaluation, since it depends on the network's frequencies.
"""

import pytest

import groundinsight as gi
from groundinsight.utils.validations import validate_impedance_formula_value

ALWAYS_INFINITE = ["1/0", "rho/0", "log(0)", "1/(f - f)", "5 + 1/0*j"]
FINE = ["rho/50", "0.5 + j*2*pi*f*1e-3", "nan", "1/(f - 50)", "rho/(2*pi*2.5)"]


@pytest.mark.parametrize("formula", ALWAYS_INFINITE)
def test_a_formula_that_is_always_infinite_is_refused(formula):
    with pytest.raises(ValueError, match="divides by zero"):
        validate_impedance_formula_value(formula)
    with pytest.raises(ValueError, match="divides by zero"):
        gi.BusType(name="x", system_type="Station", voltage_level=20.0, impedance_formula=formula)


@pytest.mark.parametrize("formula", FINE)
def test_other_formulas_pass_as_before(formula):
    assert validate_impedance_formula_value(formula) == formula
    bus_type = gi.BusType(name="x", system_type="Station", voltage_level=20.0, impedance_formula=formula)
    assert bus_type.impedance_formula == formula


def test_the_refused_formulas_are_the_ones_no_bus_could_be_built_from():
    # Second way: before the check the same formulas failed at the bus. With the
    # check skipped (model_construct) they still do, so nothing usable is refused.
    net = gi.create_network(name="n", frequencies=[50.0])
    for number, formula in enumerate(ALWAYS_INFINITE):
        bus_type = gi.BusType.model_construct(name=f"t{number}", system_type="Station", voltage_level=20.0,
                                              impedance_formula=formula)
        with pytest.raises(ValueError):
            gi.create_bus(name=f"b{number}", type=bus_type, specific_earth_resistance=100.0, network=net)
    for number, formula in enumerate(f for f in FINE if f not in ("nan", "1/(f - 50)")):
        bus_type = gi.BusType(name=f"g{number}", system_type="Station", voltage_level=20.0, impedance_formula=formula)
        gi.create_bus(name=f"g{number}", type=bus_type, specific_earth_resistance=100.0, network=net)

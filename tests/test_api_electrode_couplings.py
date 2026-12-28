# tests/test_api_electrode_couplings.py
"""
The service layer edits electrode couplings: add, remove, shrink on delete, rename.

Checked the strict way of the service tests: undo gives the serialised state
before, redo the state after, and a rejected command changes nothing.
"""

import pytest

import groundinsight as gi
import groundinsight.api as api
from groundinsight.api.editing import removal


def _network(names: str = "ABC") -> gi.Network:
    station = gi.BusType(name="ST", system_type="Substation", voltage_level=20.0, impedance_formula="rho/50")
    cable = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
    net = gi.create_network(name="cluster", frequencies=[50.0])
    for name in names:
        gi.create_bus(name=name, type=station, network=net, specific_earth_resistance=100.0)
    for k, (a, b) in enumerate(zip(names, names[1:], strict=False), start=1):
        gi.create_branch(name=f"K{k}", type=cable, from_bus=a, to_bus=b, length=0.05, network=net)
    gi.create_source(name="Q", bus="A", values={50.0: 100.0}, network=net)
    gi.create_fault(name="F", bus="C", network=net)
    return net


def _session(names: str = "ABC") -> api.ProjectSession:
    return api.ProjectSession(_network(names))


def _state(session: api.ProjectSession) -> str:
    return session.network.model_dump_json(exclude={"results", "paths"})


MATRIX = [[8.0, 1.0, 0.8], [1.0, 9.0, 0.9], [0.8, 0.9, 7.0]]
RHO = [100.0, 100.0, 100.0]

COMMANDS = [
    [api.AddElectrodeCoupling(name="G", buses=["A", "B", "C"], resistance_Ohm=MATRIX, rho_Ohm_m=RHO)],
    [api.AddElectrodeCoupling(name="G", buses=["A", "B", "C"], resistance_Ohm=MATRIX, rho_Ohm_m=RHO),
     api.AddElectrodeCoupling(name="G", buses=["A", "B"], resistance_Ohm=[[8.0, 1.1], [1.1, 9.0]],
                              rho_Ohm_m=[100.0, 100.0], overwrite=True)],
    [api.AddElectrodeCoupling(name="G", buses=["A", "B", "C"], resistance_Ohm=MATRIX, rho_Ohm_m=RHO),
     api.RemoveElectrodeCoupling(name="G")],
]


@pytest.mark.parametrize("index", range(len(COMMANDS)))
def test_undo_and_redo_restore_the_exact_state(index):
    session = _session()
    states = [_state(session)]
    for command in COMMANDS[index]:
        session.apply(command)
        states.append(_state(session))
    for expected in reversed(states[:-1]):
        session.undo()
        assert _state(session) == expected
    for expected in states[1:]:
        session.redo()
        assert _state(session) == expected


def test_the_matrix_matches_what_was_given():
    session = _session()
    session.apply(COMMANDS[0][0])
    coupling = session.network.electrode_couplings["G"]
    assert coupling.buses == ("A", "B", "C")
    assert coupling.resistance_Ohm == tuple(map(tuple, MATRIX))
    assert coupling.rho_Ohm_m == tuple(RHO)


def test_a_rejected_command_changes_nothing():
    session = _session()
    before = _state(session)
    with pytest.raises(api.CommandError):
        session.apply(api.AddElectrodeCoupling(
            name="G", buses=["A", "X"], resistance_Ohm=[[8.0, 1.0], [1.0, 9.0]], rho_Ohm_m=[100.0, 100.0],
        ))
    assert _state(session) == before
    with pytest.raises(api.CommandError):
        session.apply(api.RemoveElectrodeCoupling(name="does not exist"))
    assert _state(session) == before


def test_renaming_a_bus_carries_its_coupling_along():
    session = _session()
    session.apply(COMMANDS[0][0])
    session.apply(api.RenameBus(name="B", new_name="Haus 1"))
    assert session.network.electrode_couplings["G"].buses == ("A", "Haus 1", "C")
    session.undo()
    assert session.network.electrode_couplings["G"].buses == ("A", "B", "C")


def test_removing_a_station_shrinks_its_coupling_or_drops_it():
    session = _session()
    session.apply(COMMANDS[0][0])
    command = removal(session, [("bus", "A")])
    session.apply(command)
    assert "A" not in session.network.buses
    coupling = session.network.electrode_couplings["G"]
    assert coupling.buses == ("B", "C")
    assert coupling.resistance_Ohm == ((9.0, 0.9), (0.9, 7.0))
    session.undo()
    assert session.network.electrode_couplings["G"].buses == ("A", "B", "C")

    session.apply(removal(session, [("bus", "A"), ("bus", "B")]))
    assert "G" not in session.network.electrode_couplings
    session.undo()
    assert session.network.electrode_couplings["G"].buses == ("A", "B", "C")


PROVENANCE = {"source": "groundfield", "groundfield_version": "2026.12.0", "soil": {"kind": "homogeneous", "rho": 100.0}}


def _three_couplings() -> api.ProjectSession:
    session = _session("ABCDEFG")
    for name, buses in (("first", "AB"), ("second", "CDE"), ("third", "FG")):
        size = len(buses)
        session.apply(api.AddElectrodeCoupling(
            name=name, buses=list(buses), rho_Ohm_m=[100.0] * size, provenance=PROVENANCE, description=f"{name} group",
            resistance_Ohm=[[8.0 if i == j else 0.5 for j in range(size)] for i in range(size)]))
    return session


@pytest.mark.parametrize("edit", [
    lambda session: api.RemoveElectrodeCoupling(name="first"),
    lambda session: api.AddElectrodeCoupling(name="second", buses=["C", "D"], resistance_Ohm=[[8.0, 1.0], [1.0, 8.0]],
                                             rho_Ohm_m=[100.0, 100.0], overwrite=True),
    lambda session: removal(session, [("bus", "D")]),
    lambda session: removal(session, [("bus", "C"), ("bus", "D")]),
    lambda session: removal(session, [("bus", "A"), ("bus", "E"), ("bus", "G")]),
    lambda session: api.RenameBus(name="D", new_name="House"),
])
def test_undo_restores_the_couplings_in_their_order(edit):
    session = _three_couplings()
    before = _state(session)
    session.apply(edit(session))
    after = _state(session)
    assert after != before
    session.undo()
    assert _state(session) == before
    session.redo()
    assert _state(session) == after


def test_a_smaller_coupling_still_says_where_it_comes_from():
    session = _three_couplings()
    whole = session.network.electrode_couplings["second"]
    assert whole.provenance == gi.CharacteristicProvenance(**PROVENANCE)
    session.apply(removal(session, [("bus", "D")]))
    assert session.network.electrode_couplings["second"] == whole.without(["D"])


def test_the_tables_show_the_coupling():
    session = _session()
    session.apply(COMMANDS[0][0])
    frame = session.tables().tables["electrode_couplings"].rows
    assert {(row["bus_a"], row["bus_b"]) for row in frame} == {
        ("A", "A"), ("A", "B"), ("A", "C"), ("B", "B"), ("B", "C"), ("C", "C"),
    }

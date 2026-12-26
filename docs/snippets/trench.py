# docs/snippets/trench.py
"""
Cables in one trench: how they are entered, and what their coupling changes.

The examples of the explanation page "Cables in one trench". Two networks are
solved with every cable on its own and again with the cables in one trench:

* a substation (0.15 + j0.05 Ohm) with radial feeders of five stations
  (5 Ohm each, 0.5 km apart). The first cables of all feeders share the
  trench, the fault is at the third station of feeder 1;
* the same substation with a station (2 Ohm) that two parallel cables of 5 km
  supply, and a fault at that station.

1000 A at 50 Hz feed the fault, every cable is the library type
NA2XS(F)2Y 1x150RM/25. A third network shows the input for a trench whose
cables have no station in common.

Run it as a script: ``python docs/snippets/trench.py``.
"""

import groundinsight as gi

CABLE = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]


def station(net, name, impedance):
    """Add a bus with an electrode given by its impedance formula."""
    gi.create_bus(name=name, network=net, type=gi.BusType(
        name=f"electrode of {name}", system_type="station", voltage_level=20.0, impedance_formula=impedance))


def substation(name):
    """A network with the substation ``SUB``, where the fault current enters."""
    net = gi.create_network(name=name, frequencies=[50.0])
    station(net, "SUB", "0.15 + j*0.05*f/50")
    gi.create_source(name="infeed", bus="SUB", values={50.0: 1000.0}, network=net)
    return net


def feeders(count, km):
    """Radial feeders of five stations; ``K<k>.1``, ``km`` long, is the first cable of feeder ``k``."""
    net = substation(f"{count} feeders")
    for k in range(1, count + 1):
        before = "SUB"
        for s in range(1, 6):
            station(net, f"F{k}.{s}", "5")
            gi.create_branch(name=f"K{k}.{s}", type=CABLE, from_bus=before, to_bus=f"F{k}.{s}",
                             length=km if s == 1 else 0.5, network=net)
            before = f"F{k}.{s}"
    gi.create_fault(name="F", bus="F1.3", network=net)
    return net, [f"K{k}.1" for k in range(1, count + 1)]


def double_cable(km):
    """One station, supplied by the two cables ``K1`` and ``K2``."""
    net = substation("double cable")
    station(net, "S1", "2")
    for name in ("K1", "K2"):
        gi.create_branch(name=name, type=CABLE, from_bus="SUB", to_bus="S1", length=km, network=net)
    gi.create_fault(name="F", bus="S1", network=net)
    return net, ["K1", "K2"]


# --8<-- [start:input]
def lay_in_one_trench(net, cables, spacing):
    """Put the cables side by side, ``spacing`` m from axis to axis."""
    for place, name in enumerate(cables):
        net.update_branch(
            name, trench="Main Street", trench_position_m=place * spacing)
# --8<-- [end:input]


def key_figures(net):
    """U_E and the highest potential on another feeder in V, r, and Z_E in Ohm."""
    result = gi.run_fault(net, "F")
    potential = {bus.name: abs(complex(bus.uepr_freq[50.0])) for bus in result.buses}
    others = [u for bus, u in potential.items() if bus[0] == "F" and not bus.startswith("F1.")]
    factor = result.reduction_factor
    return potential[net.faults["F"].bus], max(others, default=None), factor.value[50.0], abs(
        complex(factor.z_earthing[50.0]))


# --8<-- [start:table]
CASES = {
    "2 feeders, 2 km, 0.2 m": (feeders(2, km=2.0), 0.2),
    "4 feeders, 2 km, 0.2 m": (feeders(4, km=2.0), 0.2),
    "6 feeders, 2 km, 0.2 m": (feeders(6, km=2.0), 0.2),
    "4 feeders, 0.5 km, 0.2 m": (feeders(4, km=0.5), 0.2),
    "4 feeders, 5 km, 0.2 m": (feeders(4, km=5.0), 0.2),
    "4 feeders, 2 km, 1 m": (feeders(4, km=2.0), 1.0),
    "4 feeders, 2 km, 20 m": (feeders(4, km=2.0), 20.0),
    "double cable, 5 km, 0.2 m": (double_cable(km=5.0), 0.2),
}
TABLE = {}
for case, ((net, cables), spacing) in CASES.items():
    alone = key_figures(net)
    lay_in_one_trench(net, cables, spacing)
    TABLE[case] = (alone, key_figures(net))
# --8<-- [end:table]


# --8<-- [start:street]
street = gi.create_network(name="street", frequencies=[50.0])
for name in ("A", "B", "C", "D"):
    station(street, name, "2")
for start, end, km in (("A", "B", 0.8), ("B", "C", 1.2), ("D", "A", 3.0)):
    gi.create_branch(name=f"{start}-{end}", type=CABLE, from_bus=start, to_bus=end,
                     length=km, network=street, trench="Street")

# A-B and B-C follow one another along the street, D-A passes 0.2 m beside them
street.update_branch("A-B", trench_position_m=0.0, trench_start_bus="A")
street.update_branch(
    "B-C", trench_position_m=0.0, trench_start_bus="B", trench_start_km=0.8)
street.update_branch(
    "D-A", trench_position_m=0.2, trench_start_bus="A", trench_length_km=1.8)
PAIRS = gi.trench_couplings(street)
# --8<-- [end:street]

if __name__ == "__main__":
    for case, figures in TABLE.items():
        for label, (u_e, other, r, z_e) in zip(("alone", "in one trench"), figures, strict=True):
            beside = "" if other is None else f", other feeders up to {other:5.1f} V"
            print(f"{case:26s} {label:13s} U_E = {u_e:5.1f} V, r = {r:.3f}, Z_E = {z_e:.3f} Ohm{beside}")
    print(PAIRS.select("branch_a", "branch_b", "distance_m", "common_length_km", "same_direction", "Z_M_Ohm"))

# docs/snippets/soil.py
"""
Electrodes in the same soil: how their coupling is entered, and what it changes.

The examples of the explanation page "Electrodes in the same soil". Two
networks are solved with every electrode on its own and again with the
coupling:

* a 20/0.4 kV station (ring electrode, 2.5 m radius, four rods) with five houses
  (foundation electrodes, 10 m x 10 m) on its PEN conductor, 25 m from one to
  the next. An overhead line without earth wire feeds 1000 A into an earth
  fault in the station;
* a substation (mesh electrode, 50 m x 100 m) and four such stations, 300 m
  from one to the next on a cable. 1000 A feed an earth fault at the third
  station.

groundfield 2026.12.0 calculated both resistance matrices, for a soil of
100 Ohm*m down to 2 m and 500 Ohm*m below (image method, segments of 0.5 m).

Run it as a script: ``python docs/snippets/soil.py``.
"""

import polars as pl

import groundinsight as gi

CABLE = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
PEN = gi.standard_branch_types()["NAYY 4x150SM 0.6/1 kV"]
OVERHEAD = gi.BranchType(
    name="overhead line without earth wire", grounding_conductor=False, self_impedance_formula="(0.3 + j*0.35*f/50)*l",
    mutual_impedance_formula="0*l", phase_impedance_formula="(0.3 + j*0.35*f/50)*l")

# --8<-- [start:matrix]
HOUSES = ["S", "H1", "H2", "H3", "H4", "H5"]
HOUSES_OHM = [  # row: the electrode that is raised, column: the one that leads 1 A into the soil
    [17.2393, 2.5427, 1.5008, 1.0384, 0.7888, 0.6354],
    [2.5427, 10.5098, 2.9350, 1.5778, 1.0645, 0.8019],
    [1.5008, 2.9350, 10.4760, 2.9251, 1.5739, 1.0645],
    [1.0384, 1.5778, 2.9251, 10.4736, 2.9252, 1.5778],
    [0.7888, 1.0645, 1.5739, 2.9252, 10.4761, 2.9352],
    [0.6354, 0.8019, 1.0645, 1.5778, 2.9352, 10.5103],
]
# --8<-- [end:matrix]

FEEDER = ["UW", "S1", "S2", "S3", "S4"]
FEEDER_OHM = [
    [2.3987, 0.2642, 0.1325, 0.0884, 0.0663],
    [0.2642, 17.2617, 0.2649, 0.1326, 0.0884],
    [0.1325, 0.2649, 17.2619, 0.2650, 0.1326],
    [0.0884, 0.1326, 0.2650, 17.2620, 0.2650],
    [0.0663, 0.0884, 0.1326, 0.2650, 17.2620],
]


def electrodes(net, buses, matrix):
    """Add the buses, each with the resistance its electrode has in the matrix."""
    for place, name in enumerate(buses):
        gi.create_bus(name=name, network=net, specific_earth_resistance=500.0, type=gi.BusType(
            name=f"electrode of {name}", system_type="station", voltage_level=20.0,
            impedance_formula=str(matrix[place][place])))


def station_with_houses():
    """The station ``S`` and the houses ``H1`` to ``H5``, fed from the substation ``UW``."""
    net = gi.create_network(name="station with five houses", frequencies=[50.0])
    electrodes(net, ["UW"], [[0.5]])
    electrodes(net, HOUSES, HOUSES_OHM)
    gi.create_branch(name="UW-S", type=OVERHEAD, from_bus="UW", to_bus="S", length=5.0, network=net)
    for start, end in zip(HOUSES[:-1], HOUSES[1:], strict=True):
        gi.create_branch(name=f"{start}-{end}", type=PEN, from_bus=start, to_bus=end, length=0.025, network=net,
                         specific_earth_resistance=500.0)
    gi.create_source(name="infeed", bus="UW", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus="S", network=net)
    return net


def feeder():
    """The substation ``UW`` and the stations ``S1`` to ``S4``."""
    net = gi.create_network(name="feeder", frequencies=[50.0])
    electrodes(net, FEEDER, FEEDER_OHM)
    for start, end in zip(FEEDER[:-1], FEEDER[1:], strict=True):
        gi.create_branch(name=f"{start}-{end}", type=CABLE, from_bus=start, to_bus=end, length=0.3, network=net,
                         specific_earth_resistance=500.0)
    gi.create_source(name="infeed", bus="UW", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus="S3", network=net)
    return net


def key_figures(net, bus):
    """Z_E in Ohm, U_E in V and the potential of one more bus in V."""
    result = gi.run_fault(net, "F")
    potential = {one.name: abs(complex(one.uepr_freq[50.0])) for one in result.buses}
    z_e = abs(complex(result.reduction_factor.z_earthing[50.0]))
    return z_e, potential[net.faults["F"].bus], potential[bus]


# --8<-- [start:input]
net = station_with_houses()
gi.create_electrode_coupling(name="station and houses", buses=HOUSES, resistance_Ohm=HOUSES_OHM, network=net)

gi.run_fault(net, "F")
print(net.res_buses("F").filter(pl.col("frequency_Hz") == 50.0).select("bus_name", "EPR_V", "I_bus_A"))
# --8<-- [end:input]


# --8<-- [start:table]
CASES = {  # the network, what is changed in it, the bus of the last column
    "station with five houses": (station_with_houses, {}, "H3"),
    "the same, PEN broken after the first house": (station_with_houses, {"H1-H2": dict(active=False)}, "H3"),
    "feeder with five stations": (feeder, {}, "S4"),
    "the same, last section an overhead line": (feeder, {"S3-S4": dict(type=OVERHEAD)}, "S4"),
}
TABLE = {}
for case, (build, changes, bus) in CASES.items():
    one = build()
    for branch, change in changes.items():
        one.update_branch(branch, **change)
    alone = key_figures(one, bus)
    buses, matrix = (HOUSES, HOUSES_OHM) if build is station_with_houses else (FEEDER, FEEDER_OHM)
    gi.create_electrode_coupling(name="soil", buses=buses, resistance_Ohm=matrix, network=one)
    TABLE[case] = (bus, alone, key_figures(one, bus))
# --8<-- [end:table]

if __name__ == "__main__":
    for case, (bus, *figures) in TABLE.items():
        for label, (z_e, u_e, other) in zip(("alone", "in one soil"), figures, strict=True):
            print(f"{case:43s} {label:12s} Z_E = {z_e:7.3f} Ohm, U_E = {u_e:7.1f} V, {bus}: {other:7.1f} V")

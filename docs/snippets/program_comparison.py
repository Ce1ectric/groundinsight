# docs/snippets/program_comparison.py
"""
Two stations and a cable, to be compared with ngspice and OpenDSS.

The worked example of the explanation page "Comparison with ngspice and
OpenDSS": station A (0.5 Ohm) feeds an earth fault of 1000 A at station B
(2 Ohm) through 5 km of the library cable NA2XS(F)2Y 1x150RM/25. The script
prints the three impedances of the cable, which the netlist
``program_comparison.cir`` (ngspice) and the script ``program_comparison.dss``
(OpenDSS) next to this file contain as numbers, and the results the two
programs have to reproduce.

Run it as a script: ``python docs/snippets/program_comparison.py``.
"""

import groundinsight as gi

# --8<-- [start:network]
net = gi.create_network(name="two stations", frequencies=[50.0])
for name, resistance in (("A", "0.5"), ("B", "2.0")):
    station = gi.BusType(name=f"station {name}", system_type="station",
                         voltage_level=20.0, impedance_formula=resistance)
    gi.create_bus(name=name, type=station, network=net)
cable = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
gi.create_branch(name="cable", type=cable, from_bus="A", to_bus="B", length=5.0, network=net)
gi.create_source(name="infeed", bus="A", values={50.0: 1000.0}, network=net)
gi.create_fault(name="F", bus="B", network=net)
result = gi.run_fault(net, "F")
# --8<-- [end:network]

# --8<-- [start:numbers]
branch = net.branches["cable"]
z_s = complex(branch.self_impedance[50.0])
z_m = complex(branch.mutual_impedance[50.0])
z_pp = complex(branch.phase_impedance[50.0]) + z_m**2 / z_s   # the formula gives Z_red
for symbol, z in (("Z_pp", z_pp), ("Z_s", z_s), ("Z_m", z_m)):
    print(f"{symbol:4s} = {z.real:.6f} + j{z.imag:.6f} Ohm")

u = {bus.name: abs(complex(bus.uepr_freq[50.0])) for bus in result.buses}
i_s = abs(complex(result.branches[0].i_s_freq[50.0]))
print(f"U_A = {u['A']:.2f} V, U_B = {u['B']:.2f} V, I_s = {i_s:.2f} A")
print(f"r = {result.reduction_factor.value[50.0]:.4f}")
# --8<-- [end:numbers]

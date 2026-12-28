# docs/snippets/cross_country_fault.py
"""
The example of the how-to "Cross-country fault".

A 20 kV network with an isolated or resonant-earthed neutral: the substation
``UW`` and two feeders of three stations each, cables with screens of 16, 25 and
35 mm2 and, as the last section of feeder B, an overhead line without an earth
wire. One line conductor has an earth fault at one station, another conductor at
a second one. The script solves one pair of locations, then every pair, sets the
current against the formula of IEC 60909-3 and checks the screens of one cable.

Run it as a script: ``python docs/snippets/cross_country_fault.py``.
"""

import cmath
import math

import polars as pl

import groundinsight as gi

# --8<-- [start:network]
SECTIONS = [  # from, to, km, type of the library, Z_1 in Ohm/km (data sheet)
    ("UW", "A1", 2.0, "NA2XS(F)2Y 1x240RM/25 12/20 kV", 0.125 + 0.11j),
    ("A1", "A2", 1.0, "NA2XS(F)2Y 1x150RM/25 12/20 kV", 0.206 + 0.12j),
    ("A2", "A3", 1.5, "NA2XS(F)2Y 1x150RM/25 12/20 kV", 0.206 + 0.12j),
    ("UW", "B1", 1.5, "NA2XS(F)2Y 1x500RM/35 12/20 kV", 0.0605 + 0.10j),
    ("B1", "B2", 1.2, "NA2XS(F)2Y 1x95RM/16 12/20 kV", 0.320 + 0.13j),
    ("B2", "B3", 1.0, "94-AL1/15-ST1A 20 kV overhead line, no earth wire",
     0.306 + 0.36j),
]
substation = gi.BusType(name="substation", system_type="Substation",
                        voltage_level=20.0, impedance_formula="0.5")
# a ring electrode, 5.9 Ohm in soil of 100 Ohm*m, the default
station = gi.BusType(name="station", system_type="Station", voltage_level=20.0,
                     impedance_formula="2*rho/(3*1.13*sqrt(100.0))")

net = gi.create_network(name="two feeders", frequencies=[50.0])
gi.create_bus(name="UW", type=substation, network=net)
types = gi.standard_branch_types()
route = {"UW": {}}  # per station the sections from the infeed, with Z_1 in Ohm
for start, end, km, line, z_1 in SECTIONS:
    gi.create_bus(name=end, type=station, network=net)
    gi.create_branch(name=f"{start}-{end}", type=types[line], length=km,
                     from_bus=start, to_bus=end, network=net)
    route[end] = route[start] | {f"{start}-{end}": z_1 * km}
# --8<-- [end:network]


# --8<-- [start:loop]
E = 1.1 * 20e3  # c * U_n in V, the voltage between the two faulted conductors
I_K3 = 12e3  # three-phase short-circuit current at UW in A, with R/X = 0.1
Z_Q = E / (math.sqrt(3) * I_K3) * (0.1 + 1j) / abs(0.1 + 1j)


def common_way(first, second):
    """Z_1 in Ohm of the sections that lead from the infeed to both locations."""
    return sum(z for name, z in route[first].items() if name in route[second])
# --8<-- [end:loop]


# --8<-- [start:pair]
gi.create_fault(name="first", bus="A3", network=net)
gi.create_voltage_source(
    name="second", bus="B2", voltage={50.0: E},
    source_impedance={50.0: 2 * (Z_Q + common_way("A3", "B2"))}, network=net)
gi.run_fault(net, "first")
potentials = {bus: cmath.rect(volts, math.radians(angle)) for bus, volts, angle in
              net.res_buses("first").filter(~pl.col("is_rms"))
              .select("bus_name", "EPR_V", "EPR_degree").iter_rows()}
# --8<-- [end:pair]


# --8<-- [start:swap]
def solve(first, second):
    """Key figures at ``first`` with another conductor faulted at ``second``."""
    net.faults["first"].bus = first
    net.sources["second"].bus = second
    impedance = 2 * (Z_Q + common_way(first, second))
    net.sources["second"].source_impedance = {50.0: impedance}
    gi.run_fault(net, "first")
    return net.res_fault("first").row(0, named=True)


at_a3, at_b2 = solve("A3", "B2"), solve("B2", "A3")
# --8<-- [end:swap]

# --8<-- [start:sweep]
net.sources["second"].bus = "UW"
net.sources["second"].source_impedance = {50.0: 2 * Z_Q}  # no section leads to UW
with_uw = gi.run_fault_sweep(net).to_polars().filter(~pl.col("is_rms"))
# --8<-- [end:sweep]

# --8<-- [start:pairs]
pairs = pl.DataFrame([
    {"second": second} | solve(first, second)
    for first in net.buses for second in net.buses if first != second])
highest = pairs.sort("U_E_V", descending=True).unique(
    "fault_bus", keep="first", maintain_order=True)
# --8<-- [end:pairs]


# --8<-- [start:iec]
def iec_60909_3(first, second):
    """I_kEE in A after IEC 60909-3 for two locations in a radial network."""
    rest = route[first].keys() ^ route[second].keys()  # not the common way
    loops = sum(complex(net.branches[name].phase_impedance[50.0])
                for name in rest)
    return E / abs(2 * (Z_Q + common_way(first, second)) + loops)
# --8<-- [end:iec]


# --8<-- [start:screens]
warm = net.branches["B1-B2"].type.model_copy(update={
    "name": "95/16 in operation", "theta_initial_C": 70.0,
    "theta_final_C": gi.final_temperature("Cu", "XLPE")})
net.update_branch("B1-B2", type=warm)
ends = solve("B1", "B2")
loop = E / cmath.rect(ends["I_F_A"], math.radians(ends["I_F_degree"]))
limits = gi.check_conductor_limits(
    net, "first", t_k_s=1.0, r_to_x=loop.real / loop.imag)
# --8<-- [end:screens]

if __name__ == "__main__":
    print(f"faults at A3 and B2: I_kEE = {at_a3['I_F_A']:.0f} A")
    for row in (at_a3, at_b2):
        print(f"  {row['fault_bus']}: U_E = {row['U_E_V']:.0f} V, Z_E = {row['Z_E_Ohm']:.3f} Ohm, r = {row['r']:.3f}")
    print(f"  between A3 and B2: {abs(potentials['A3'] - potentials['B2']):.0f} V")

    print("\n           second fault at UW     highest of all pairs")
    print("station   I_kEE / A   U_E / V    U_E / V  second fault")
    for bus in net.buses:
        uw, top = (table.row(by_predicate=pl.col("fault_bus") == bus, named=True) for table in (with_uw, highest))
        print(f"{bus:>7}   {uw['I_F_A']:9.0f}   {uw['U_E_V']:7.0f}    {top['U_E_V']:7.0f}  {top['second']:>12}")

    print("\nI_kEE after IEC 60909-3 and with the electrodes")
    for first, second in (("A3", "B2"), ("A3", "B3")):
        print(f"  {first} and {second}: {iec_60909_3(first, second):.0f} A, {solve(first, second)['I_F_A']:.0f} A")

    screens = limits.row(by_predicate=pl.col("branch_name") == "B1-B2", named=True)
    print(f"\nfaults at B1 and B2: I_kEE = {ends['I_F_A']:.0f} A")
    print(f"  screens of B1-B2: {screens['I_s_rms_A']:.0f} A, for 1 s I_th = {screens['I_th_A']:.0f} A, "
          f"I_adm = {screens['I_admissible_A']:.0f} A")

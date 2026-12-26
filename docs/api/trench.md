# Cables in one trench

Branches that name the same trench (`Branch.trench`) couple inductively over the
length they share. How a trench is entered, what the coupling changes and which
model stands behind it is on the page
[Cables in one trench](../explanation/trench.md); the fields are documented with
[`Branch`](core_models.md).

`trench_couplings` lists the coupled pairs of a network as the solver uses them,
with distance, common length, direction and mutual impedance. It solves
nothing, so it is the place to check an input:

```python
import groundinsight as gi

station = gi.BusType(name="station", system_type="MV", voltage_level=20.0, impedance_formula="2")
cable = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]

net = gi.create_network(name="two feeders", frequencies=[50.0])
for bus in ("UW", "S1", "S2"):
    gi.create_bus(name=bus, type=station, network=net)
gi.create_branch(name="K1", type=cable, from_bus="UW", to_bus="S1", length=2.0, network=net,
                 trench="Main Street", trench_position_m=0.0)
gi.create_branch(name="K2", type=cable, from_bus="UW", to_bus="S2", length=3.0, network=net,
                 trench="Main Street", trench_position_m=0.2, trench_length_km=1.5)

print(gi.trench_couplings(net).select("branch_a", "branch_b", "distance_m", "common_length_km", "Z_M_Ohm"))
```

::: groundinsight.trench
    options:
      members:
        - trench_couplings
        - TRENCH_COUPLINGS_SCHEMA

# Electrodes in the same soil

An `ElectrodeCoupling` says how the electrodes of some buses influence each other
through the soil: it holds their resistance matrix from a field calculation. What
the coupling changes, how it is entered and which model stands behind it is on the
page [Electrodes in the same soil](../explanation/soil-coupling.md).

[`groundinsight.integrations.groundfield.adapt`](core_models.md#groundinsight.integrations.groundfield.adapt)
calculates the matrix with groundfield and returns a copy of the network with it.
[`create_electrode_coupling`](network_operations.md#groundinsight.network_operations.create_electrode_coupling)
enters a matrix from any field program:

```python
import groundinsight as gi

net = gi.create_network(name="station and house", frequencies=[50.0])
for name, resistance in (("UW", 0.5), ("S", 17.2), ("H", 10.5)):
    gi.create_bus(name=name, network=net, type=gi.BusType(
        name=f"electrode {name}", system_type="station", voltage_level=20.0, impedance_formula=str(resistance)))
line = gi.BranchType(name="overhead line", grounding_conductor=False, self_impedance_formula="(0.3 + j*0.35)*l",
                     mutual_impedance_formula="0*l")
gi.create_branch(name="UW-S", type=line, from_bus="UW", to_bus="S", length=5.0, network=net)
gi.create_source(name="infeed", bus="UW", values={50.0: 100.0}, network=net)
gi.create_fault(name="F", bus="S", network=net)

gi.create_electrode_coupling(name="station and house", buses=["S", "H"],
                             resistance_Ohm=[[17.2, 2.5], [2.5, 10.5]], network=net)
gi.run_fault(net, "F")
print(net.res_buses("F").filter(bus_name="H", frequency_Hz=50.0)["EPR_V"].item())   # 250 V: 2.5 Ohm times 100 A
print(net.electrode_couplings["station and house"].to_frame())
```

`Network.electrode_couplings` holds the couplings by name.
`Network.add_electrode_coupling(coupling, overwrite=False)` adds one that exists
already and `Network.remove_electrode_coupling(name)` takes it out again. A bus of a
coupling cannot be removed from the network; `coupling.without(["H"])` is the coupling
of the others.

::: groundinsight.models.electrode_coupling
    options:
      members:
        - ElectrodeCoupling
        - ELECTRODE_COUPLING_SCHEMA

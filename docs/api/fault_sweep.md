# Fault at every bus

A fault at every bus, one after another, in one call: `run_fault_sweep`
returns the key figures of `Network.res_fault` for each location -- fault
current, `U_E`, `Z_E`, reduction factor, earth current, the highest EPR, touch
voltage and transferred potential in the network -- as one table. The numbers
are those of one `run_fault` per bus. They come from one factorisation per
frequency instead of one per location, which makes the difference between
seconds and minutes on a large network
([how it works](../explanation/theory.md#fault-at-every-bus),
[measured times](../howto/performance.md#a-fault-at-every-bus)).

```python
import polars as pl

import groundinsight as gi
from groundinsight.api.examples import build_mv_ring

sweep = gi.run_fault_sweep(build_mv_ring(20))
rms = sweep.to_polars().filter(pl.col("is_rms"))
print(rms.sort("U_E_V", descending=True).select("fault_bus", "U_E_V").head(3))
```

No fault has to be defined on the network, and nothing is stored on it. A bus
where `run_fault` would refuse the fault is missing from the table;
`FaultSweepResult.failures` has the reason. The potentials and shield currents
of the whole network for one of the faults are what `run_fault` is for.

::: groundinsight.simulation.fault_sweep
    options:
      members:
        - run_fault_sweep
        - FaultSweepResult
        - FAULT_SWEEP_SCHEMA

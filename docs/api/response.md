# Characterising a location without its electrode

What does the network do *at* a given station, independently of the electrode
installed there?

Adding an electrode is a rank-one change to the system `run_fault` solves, so
every nodal voltage is a Möbius function of its admittance. Two solves with the
electrode removed therefore determine the response for **every** electrode,
exactly and at no further cost — measured against genuine solves from 0.05 Ω to
500 Ω and at a complex value, the closed form agrees to `3e-15` relative. That
includes networks in which the phase currents follow the electrode: with a
voltage source, whose current `fault_current` gives for every electrode, and in
a ring of different cables.

The two extremes — no electrode and an ideal one — are the endpoints of that
curve, and both are exact limits rather than numerical stand-ins. `Z_network`,
the driving-point impedance with the local electrode removed, is the
site-independent number the whole analysis is built around.

See [Characterising a location without its electrode](../explanation/decomposition.md#characterising-a-location-without-its-electrode)
and [Where the phase currents follow the electrode](../explanation/decomposition.md#where-the-phase-currents-follow-the-electrode).

::: groundinsight.analysis.response
    options:
      members:
        - BusResponse
        - bus_response

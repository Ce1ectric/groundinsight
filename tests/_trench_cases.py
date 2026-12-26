# tests/_trench_cases.py
"""
Networks with cables in one trench, built from the types of the library.

:func:`feeders` is the usual case, cables that leave a substation together;
:func:`street` draws at random whatever a trench can hold. Both are solved for
fault ``"F1"``, by the trench tests against the reference solver and by the
program comparison against ngspice and OpenDSS.
"""

from __future__ import annotations

import random
from typing import Optional, Sequence

import groundinsight as gi

TYPES = gi.standard_branch_types()

#: Medium-voltage cables with 16, 25 and 35 mm2 of screen.
CABLES = (
    "NA2XS(F)2Y 1x95RM/16 12/20 kV",
    "NA2XS(F)2Y 1x150RM/25 12/20 kV",
    "N2XS(F)2Y 1x240RM/25 12/20 kV",
    "NA2XS(F)2Y 1x500RM/35 12/20 kV",
)
#: The cable of the feeders.
CABLE = CABLES[1]
#: An overhead line without earth wire interrupts the screens.
OVERHEAD = "94-AL1/15-ST1A 20 kV overhead line, no earth wire"


def add_station(net: gi.Network, name: str, impedance: Optional[complex]) -> None:
    """Add a bus with an electrode of the given 50 Hz impedance; ``None`` is a bus without electrode."""
    formula = "nan" if impedance is None else f"{impedance.real!r} + j*{impedance.imag!r}*f/50"
    gi.create_bus(name=name, network=net, type=gi.BusType(
        name=f"electrode {name}", system_type="station", voltage_level=20.0, impedance_formula=formula))


def feeders(
    count: int, km: float = 2.0, spacing: float = 0.2, *, trench: bool = True,
    frequencies: Sequence[float] = (50.0,), cables: Sequence[str] = (CABLE,), stations: int = 5,
) -> gi.Network:
    """
    A substation with radial feeders whose first cables lie side by side.

    Feeder ``k`` serves the stations ``F<k>.1`` to ``F<k>.<stations>``, 5 Ohm
    each; its first cable is ``K<k>.1``, ``km`` long, the others are 0.5 km.
    1000 A enter the substation ``SUB`` (0.15 Ohm + j0.05 Ohm) at every
    frequency, the fault is at the third station of feeder 1, or at its last.

    Parameters
    ----------
    count : int
        Number of feeders.
    km : float
        Length of the first cables, all of it in the trench.
    spacing : float
        Distance of neighbouring axes in m.
    trench : bool
        ``False`` leaves the fields empty.
    frequencies : sequence of float
        Network frequencies in Hz.
    cables : sequence of str
        Types of the feeders, taken in turn.
    stations : int
        Stations per feeder.
    """
    net = gi.create_network(name=f"{count} feeders", frequencies=list(frequencies))
    add_station(net, "SUB", 0.15 + 0.05j)
    for k in range(1, count + 1):
        before = "SUB"
        for s in range(1, stations + 1):
            add_station(net, f"F{k}.{s}", 5.0 + 0j)
            place = {"trench": "main street", "trench_position_m": (k - 1) * spacing} if trench and s == 1 else {}
            gi.create_branch(
                name=f"K{k}.{s}", type=TYPES[cables[(k - 1) % len(cables)]], from_bus=before, to_bus=f"F{k}.{s}",
                length=km if s == 1 else 0.5, network=net, **place)
            before = f"F{k}.{s}"
    gi.create_source(name="Q", bus="SUB", values=dict.fromkeys(frequencies, 1000.0), network=net)
    gi.create_fault(name="F1", bus=f"F1.{min(3, stations)}", network=net)
    return net


def street(seed: int, frequencies: Sequence[float] = (0.0, 50.0, 150.0, 350.0)) -> gi.Network:
    """
    A random network along one trench.

    Three to seven stations stand 0.1 to 3 km apart in a street. A cable joins
    each to the next, one to four more pass by stations or run in parallel, so
    most networks are meshed. Six of seven branches lie in the trench, each at
    its own position, in either direction, a third of them only with a part of
    their length; one whose shield is interrupted takes part with its phase
    conductor alone. The soils differ. A current or Thevenin source and
    sometimes a second current source feed the fault.

    Parameters
    ----------
    seed : int
        Seed of the generator.
    frequencies : sequence of float
        Network frequencies in Hz.
    """
    rnd = random.Random(seed)
    net = gi.create_network(name=f"street {seed}", frequencies=list(frequencies))
    names = [f"S{k}" for k in range(rnd.randint(3, 7))]
    place = [0.0]
    for _ in names[1:]:
        place.append(round(place[-1] + 10 ** rnd.uniform(-1, 0.5), 3))
    for name in names:
        add_station(net, name, complex(round(10 ** rnd.uniform(-1, 1.5), 4), round(10 ** rnd.uniform(-3, 0), 4)))
    pairs = [(k - 1, k) for k in range(1, len(names))]
    pairs += [tuple(rnd.sample(range(len(names)), 2)) for _ in range(rnd.randint(1, 4))]
    for k, pair in enumerate(pairs):
        a, b = rnd.sample(pair, 2)
        first, km = min(pair, key=place.__getitem__), abs(place[a] - place[b])
        trench = {}
        if rnd.random() < 6 / 7:
            trench = {
                "trench": "street", "trench_position_m": round(0.07 * (k + 1) + rnd.uniform(0, 0.05), 4),
                "trench_start_bus": names[first], "trench_start_km": place[first],
                "trench_length_km": km * rnd.uniform(0.2, 1) if rnd.random() < 1 / 3 else None,
            }
        gi.create_branch(
            name=f"L{k}", type=TYPES[rnd.choice(CABLES + ((OVERHEAD,) if k else ()))], from_bus=names[a],
            to_bus=names[b], length=km, specific_earth_resistance=rnd.choice([30.0, 100.0, 500.0]), network=net,
            **trench)
    source, fault = rnd.sample(names, 2)
    if rnd.random() < 0.5:
        gi.create_voltage_source(
            name="Q", bus=source, network=net, voltage=dict.fromkeys(frequencies, 11547.0),
            source_impedance={f: complex(0.5, 5 * f / 50) for f in frequencies})
    else:
        gi.create_source(name="Q", bus=source, values=dict.fromkeys(frequencies, 1000.0), network=net)
    if rnd.random() < 0.4:
        gi.create_source(name="Q2", bus=rnd.choice(names), values=dict.fromkeys(frequencies, 300 - 200j), network=net)
    gi.create_fault(name="F1", bus=fault, network=net)
    return net

# tests/_random_networks.py
"""
Random networks with everything a network can hold.

A solver that is right for every single feature can still be wrong where two
of them meet: a broken screen next to a voltage source, a station without
electrode behind an open phase conductor. :func:`network` draws networks in
which they do meet, for tests that compare two ways to the same result.

What it draws from:

* stations with an electrode between 0.1 and 200 Ohm, some of it reactive, or
  without one, a few of them inactive, some with factors for touch voltage and
  transferred potential;
* cables with a screen of 16, 25 or 35 mm2 or an aluminium sheath, overhead
  lines with and without earth wire, cables with a broken screen, with an open
  phase conductor or without a declared phase impedance;
* trees, rings and meshes, parallel cables, islands, cables in one trench;
* one to four current and voltage sources of any phase angle, some without a
  value at one of the frequencies;
* one to three frequencies, 0 Hz and 16.7 Hz among them;
* with ``levels`` two voltage levels with sources and neutral-point elements.
"""

from __future__ import annotations

import math
import random
from typing import Dict, NamedTuple, Optional

import groundinsight as gi

#: Ohm/km at 50 Hz of shield and phase conductor with earth return and of the coupling between them.
CONDUCTORS = {
    "16 mm2": (1.20 + 0.66j, 0.05 + 0.60j, 0.27 + 0.75j),
    "25 mm2": (0.75 + 0.65j, 0.05 + 0.60j, 0.21 + 0.73j),
    "35 mm2": (0.55 + 0.65j, 0.05 + 0.60j, 0.17 + 0.72j),
    "aluminium sheath": (0.29 + 0.60j, 0.05 + 0.60j, 0.27 + 0.75j),
    "earth wire": (0.60 + 0.95j, 0.05 + 0.35j, 0.36 + 0.72j),
}

#: How often a kind of branch is drawn.
KINDS = {
    "16 mm2": 3, "25 mm2": 3, "35 mm2": 3, "aluminium sheath": 4, "earth wire": 2, "no earth wire": 2,
    "broken screen": 0.7, "open phase conductor": 0.6, "no coupling": 0.6,
    "phase undeclared": 1, "broken screen, phase undeclared": 0.4, "no earth wire, phase undeclared": 0.4,
}

FREQUENCIES = ([50.0], [50.0], [50.0, 250.0], [50.0, 150.0, 350.0], [0.0, 50.0], [16.7, 50.0])


class Case(NamedTuple):
    """
    A network without a fault, and what the faults on it are to have in common.

    Attributes
    ----------
    network : gi.Network
        The network.
    scalings : dict of float to float
        ``Fault.scalings``.
    voltage_level : float or None
        ``Fault.voltage_level``.
    """

    network: gi.Network
    scalings: Dict[float, float]
    voltage_level: Optional[float]


def _with_earth_return(z: complex) -> str:
    """Ohm/km over f from the value at 50 Hz; the soil contributes 0.05 Ohm/km there and grows with f."""
    return f"({z.real - 0.05!r} + 0.05*f/50 + j*{z.imag!r}*f/50)"


def _branch_types(level: Optional[float]) -> Dict[str, gi.BranchType]:
    """Every kind of branch, for a voltage level with charging currents."""
    shielded = {}
    for name, (z_s, z_m, z_p) in CONDUCTORS.items():
        z_s, z_m, z_p = map(_with_earth_return, (z_s, z_m, z_p))
        shielded[name] = dict(self_impedance_formula=f"{z_s}*l", mutual_impedance_formula=f"{z_m}*l",
                              phase_impedance_formula=f"({z_p} - {z_m}**2/{z_s})*l")
    cable = shielded["35 mm2"]
    conductor = f"{_with_earth_return(CONDUCTORS['35 mm2'][2])}*l"
    bare = dict(grounding_conductor=False, self_impedance_formula="nan", mutual_impedance_formula="0")
    fields = {
        **shielded,
        "no earth wire": dict(bare, phase_impedance_formula=conductor),
        "broken screen": dict(cable, self_impedance_formula="nan", phase_impedance_formula=conductor),
        "open phase conductor": dict(cable, phase_impedance_formula="nan"),
        "no coupling": dict(cable, mutual_impedance_formula="0", phase_impedance_formula=conductor),
        "phase undeclared": dict(cable, phase_impedance_formula=None),
        "broken screen, phase undeclared": dict(cable, self_impedance_formula="nan", phase_impedance_formula=None),
        "no earth wire, phase undeclared": bare,
    }
    overhead = {"earth wire", "no earth wire", "no earth wire, phase undeclared"}
    if level is not None:
        for name, values in fields.items():
            values = fields[name] = dict(values, voltage_level=level)
            values["c_earth_nf_per_km" if name in overhead else "c_shield_nf_per_km"] = 5.0 if name in overhead else 250.0
    return {name: gi.BranchType(name=f"{name} {level}", **{"grounding_conductor": True, **values})
            for name, values in fields.items()}


BRANCH_TYPES = {level: _branch_types(level) for level in (None, 20.0, 110.0)}


def network(seed: int, levels: bool = False) -> Case:
    """
    Draw a network.

    Parameters
    ----------
    seed : int
        Seed of the generator.
    levels : bool
        Whether branches and sources belong to voltage levels and
        neutral-point elements feed the faults as well.

    Returns
    -------
    Case
        See there.
    """
    rnd = random.Random(seed)
    net = gi.create_network(name=f"random {seed}", frequencies=list(rnd.choice(FREQUENCIES)))
    _add_stations(net, rnd, rnd.randint(2, 9))
    _add_branches(net, rnd, levels)
    _add_sources(net, rnd, levels)
    if levels:
        _add_neutrals(net, rnd)
    scalings = {f: round(rnd.uniform(0.2, 1.2), 2) for f in net.frequencies}
    scalings = rnd.choice([{}, {}, scalings, {net.frequencies[-1]: 0.7}, dict.fromkeys(net.frequencies, 0.0)])
    return Case(net, scalings, rnd.choice([None, None, 20.0, 110.0]) if levels else None)


def couple_electrodes(net: gi.Network, seed: int) -> None:
    """
    Put the electrodes of a network into the same soil, in groups of two to five.

    The electrodes of a group lie at random places. The mutual resistance of
    two of them falls with their distance from nearly the geometric mean of
    their own resistances, where they almost touch, to about 1 % of it. A bus
    can be in a group without having an electrode, or out of service.

    Parameters
    ----------
    net : gi.Network
        A network of :func:`network`, changed in place.
    seed : int
        Seed of the generator.
    """
    rnd = random.Random(seed)
    names = rnd.sample(list(net.buses), len(net.buses))
    while len(names) > 1:
        group = [names.pop() for _ in range(min(rnd.randint(2, 5), len(names)))]
        if len(group) < 2 or rnd.random() < 0.2:
            continue
        places = [complex(rnd.uniform(0, 3), rnd.uniform(0, 3)) for _ in group]
        first = net.frequencies[0]
        own = [abs(net.buses[name].impedance[first].real) for name in group]
        own = [resistance if 0 < resistance < 1e6 else 10.0 for resistance in own]
        net.add_electrode_coupling(gi.ElectrodeCoupling(
            name=f"soil at {group[0]}", buses=group,
            resistance_Ohm=[[math.sqrt(r_i * r_j) * math.exp(-abs(p_i - p_j)) for r_j, p_j in zip(own, places, strict=True)]
                            for r_i, p_i in zip(own, places, strict=True)],
            # The network has at most the resistivity of the field calculation.
            rho_Ohm_m=[net.buses[name].specific_earth_resistance * rnd.choice([1.0, 1.0, 2.0, 5.0]) for name in group],
        ))


def _add_stations(net: gi.Network, rnd: random.Random, count: int) -> None:
    without_electrode = rnd.choice([0.0, 0.0, 0.1, 0.3])
    with_factors = rnd.random() < 0.4
    for k in range(count):
        resistance, reactance = rnd.choice([0.1, 0.5, 1.0, 2.0, 5.0, 20.0, 200.0]), rnd.choice([0.0, 0.0, 0.2, 1.0])
        formula = "nan" if rnd.random() < without_electrode else f"{resistance!r} + j*{reactance!r}*f/50"
        gi.create_bus(name=f"S{k}", network=net, type=gi.BusType(
            name=f"station {k}", system_type="station", voltage_level=20.0, impedance_formula=formula))
    for k, bus in enumerate(net.buses.values()):
        bus.active = k == 0 or rnd.random() > 0.04
        if with_factors:  # what an EarthingCharacteristic would leave on the bus
            for field in ("k_touch", "k_transfer"):
                if rnd.random() < 0.6:
                    setattr(bus, field, {f: round(rnd.uniform(0.1, 1.0), 2) for f in net.frequencies})


def _add_branches(net: gi.Network, rnd: random.Random, levels: bool) -> None:
    names = list(net.buses)
    pairs = [(names[rnd.randrange(k)], names[k]) for k in range(1, len(names)) if rnd.random() > 0.05]
    pairs += [tuple(rnd.sample(names, 2)) for _ in range(rnd.choice([0, 0, 1, 2, 4]))]
    if pairs and rnd.random() < 0.3:
        pairs.append(rnd.choice(pairs))  # a parallel cable
    trenches = rnd.random() < 0.35
    for k, pair in enumerate(pairs):
        start, end = rnd.sample(pair, 2)
        kind = rnd.choices(list(KINDS), list(KINDS.values()))[0]
        level = rnd.choices([20.0, 110.0, None], [5, 2, 1])[0] if levels else None
        place = {}
        if trenches and rnd.random() < 0.6 and kind != "open phase conductor" and "broken" not in kind:
            place = {"trench": f"at {min(pair)}", "trench_position_m": 0.2 * k, "trench_start_bus": min(pair)}
        gi.create_branch(name=f"L{k}", type=BRANCH_TYPES[level][kind], from_bus=start, to_bus=end,
                         length=round(rnd.uniform(0.2, 6.0), 2), network=net, **place)
        net.branches[f"L{k}"].active = rnd.random() > 0.05


def _add_sources(net: gi.Network, rnd: random.Random, levels: bool) -> None:
    voltage = rnd.random() < 0.5
    for k in range(rnd.randint(1, 4)):
        bus = rnd.choice(list(net.buses))
        values = {f: complex(rnd.uniform(-1, 1), rnd.uniform(-1, 1)) * 1000 / (1 + f / 50) for f in net.frequencies}
        if len(values) > 1 and rnd.random() < 0.1:
            values.pop(rnd.choice(net.frequencies))  # SOURCE_FREQUENCY_GAP
        level = rnd.choice([20.0, 110.0, None]) if levels else None
        if voltage and rnd.random() < 0.6:
            r, x = rnd.choice([(0.5, 2.0), (2.0, 0.0), (0.1, 1.0), (0.3, 0.1), (5.0, 15.0)])
            gi.create_voltage_source(name=f"Q{k}", bus=bus, network=net, voltage={f: 11.5 * v for f, v in values.items()},
                                     source_impedance={f: complex(r, x * f / 50) for f in values})
            net.sources[f"Q{k}"].voltage_level = level
        else:
            gi.create_source(name=f"Q{k}", bus=bus, values=values, voltage_level=level, network=net)


def _add_neutrals(net: gi.Network, rnd: random.Random) -> None:
    for k in range(rnd.randint(0, 2)):
        common = dict(name=f"N{k}", bus=rnd.choice(list(net.buses)), voltage_level=rnd.choice([20.0, 20.0, 110.0]),
                      network=net)
        if rnd.random() < 0.5:
            common["harmonic_currents"] = {f: complex(rnd.uniform(0, 5), rnd.uniform(-5, 5))
                                           for f in net.frequencies if f != 50.0}
        kind = rnd.randrange(3)
        if kind == 0:
            gi.create_isolated_neutral(remaining_capacitive_current=rnd.choice([0.0, 30.0]), **common)
        elif kind == 1:
            gi.create_resonant_neutral(
                coil_current=rnd.choice([0.0, 40.0, 120.0]), active_residual_current=rnd.choice([0.0, 4.0]),
                remaining_capacitive_current=rnd.choice([0.0, 90.0]), **common)
        else:
            gi.create_low_impedance_neutral(current=rnd.choice([500.0, 1500.0]), **common)

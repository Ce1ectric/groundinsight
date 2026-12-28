# tests/_transient_cases.py

"""
Networks and waveforms for the transient tests: one description, two models.

:func:`build` turns a :class:`tests._transient_reference.RefNetwork` into a
``groundinsight`` network. Its formulas and its lumped fields describe the same
conductors, so ``gi.run_fault``, both transient solvers and the reference
calculate one and the same network. The phase conductor is declared the way
the package asks for it, as ``Z_pp - Z_m**2 / Z_s``.

:data:`CASES` are the networks of the comparison: a feeder, a ring of two cable
types, a ring with an overhead line that has no earth wire, and a mesh of
everything with a parallel cable, each fed by a current or a voltage source.
"""

import math
import warnings
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

import groundinsight as gi
from tests._transient_reference import RefBranch, RefNetwork, RefSource

W50 = 2.0 * math.pi * 50.0

#: Ohm/km at 50 Hz: shield and phase conductor with earth return, coupling.
KINDS: Dict[str, Dict[str, float]] = {
    "cable": dict(R_s=0.29, X_s=0.60, R_m=0.05, X_m=0.60, R_p=0.27, X_p=0.75),
    "large cable": dict(R_s=0.22, X_s=0.58, R_m=0.05, X_m=0.58, R_p=0.11, X_p=0.71),
    "thin screen": dict(R_s=1.20, X_s=0.66, R_m=0.05, X_m=0.60, R_p=0.27, X_p=0.75),
    "earth wire": dict(R_s=0.60, X_s=0.95, R_m=0.05, X_m=0.35, R_p=0.36, X_p=0.72),
    "no earth wire": dict(R_p=0.36, X_p=0.72),
}


def section(name: str, start: str, end: str, km: float, kind: str) -> RefBranch:
    """A line of a given length and kind."""
    per_km = {key: value * km / (W50 if key[0] == "X" else 1.0) for key, value in KINDS[kind].items()}
    names = {"R_s": "R_s", "X_s": "L_s", "R_m": "R_m", "X_m": "M", "R_p": "R_p", "X_p": "L_p"}
    return RefBranch(name, start, end, shield="R_s" in per_km, **{names[key]: value for key, value in per_km.items()})


def _impedance(R: float, L: float) -> str:
    return f"({float(R)!r} + j*2*pi*f*{float(L)!r})"


def _bus_type(name: str, R: float, L: Optional[float], C: Optional[float]) -> gi.BusType:
    parallel = [f"1/{float(R)!r}"]
    if L is not None:
        parallel.append(f"1/(j*2*pi*f*{float(L)!r})")
    if C is not None:
        parallel.append(f"j*2*pi*f*{float(C)!r}")
    return gi.BusType(
        name=name, system_type="station", voltage_level=20.0,
        impedance_formula=repr(float(R)) if len(parallel) == 1 else f"1/({' + '.join(parallel)})",
        R_formula=repr(float(R)), L_formula=None if L is None else repr(float(L)),
        C_formula=None if C is None else repr(float(C)),
    )


def _branch_type(name: str, b: RefBranch, declare_phase: bool) -> gi.BranchType:
    reduced = _impedance(b.R_p, b.L_p)
    fields = dict(grounding_conductor=False, self_impedance_formula="nan", mutual_impedance_formula="0")
    if b.shield:
        z_s, z_m = _impedance(b.R_s, b.L_s), _impedance(b.R_m, b.M)
        reduced += f" - {z_m}**2/{z_s}"
        fields = dict(
            grounding_conductor=True, self_impedance_formula=z_s, mutual_impedance_formula=z_m,
            R_self_formula=repr(float(b.R_s)), L_self_formula=repr(float(b.L_s)),
            R_mutual_formula=repr(float(b.R_m)), M_mutual_formula=repr(float(b.M)),
        )
    if not b.phase:
        fields["phase_impedance_formula"] = "nan"
    elif declare_phase:
        fields["phase_impedance_formula"] = reduced
    return gi.BranchType(name=name, **fields)


def build(
    rn: RefNetwork, *, name: str = "transient", frequencies: Sequence[float] = (50.0,),
    values: Optional[Mapping[str, complex]] = None, declare_phase: bool = True,
    trench: Optional[Mapping[str, Tuple[str, float, str]]] = None,
) -> gi.Network:
    """
    The ``groundinsight`` model of a network.

    Parameters
    ----------
    rn : RefNetwork
        The network.
    name : str
        Name of the model.
    frequencies : sequence of float
        Its frequencies.
    values : mapping of str to complex, optional
        Current or EMF of the sources as RMS phasor, at every frequency the
        same; 1000 A and 11547 V where it says nothing.
    declare_phase : bool
        ``False`` leaves out the phase impedance, so the package takes its
        proxy.
    trench : mapping of str to tuple of (str, float, str), optional
        Trench, position in it in m and bus it starts at, per branch.

    Returns
    -------
    gi.Network
        The model with the fault ``"F1"``.
    """
    net = gi.create_network(name=name, frequencies=list(frequencies))
    for bus, (R, L, C) in rn.electrodes.items():
        gi.create_bus(name=bus, type=_bus_type(f"{name} {bus}", R, L, C), network=net)
    for b in rn.branches:
        lies = dict(zip(("trench", "trench_position_m", "trench_start_bus"), (trench or {}).get(b.name, ()), strict=False))
        gi.create_branch(name=b.name, type=_branch_type(f"{name} {b.name}", b, declare_phase), from_bus=b.from_bus,
                         to_bus=b.to_bus, length=1.0, network=net, **lies)
    for s in rn.sources:
        value = (values or {}).get(s.name, 1000.0 if s.R is None else 11547.0)
        phasors = {float(f): complex(value) for f in frequencies}
        if s.R is None:
            gi.create_source(name=s.name, bus=s.bus, values=phasors, network=net)
        else:
            gi.create_voltage_source(
                name=s.name, bus=s.bus, voltage=phasors, network=net,
                source_impedance={float(f): complex(s.R, 2.0 * math.pi * f * (s.L or 0.0)) for f in frequencies},
            )
    if rn.soil:
        mutual = {frozenset(pair): resistance for *pair, resistance in rn.soil}
        shared = sorted(frozenset().union(*mutual))
        gi.create_electrode_coupling(name="soil", buses=shared, network=net, resistance_Ohm=[
            [rn.electrodes[a][0] if a == b else mutual.get(frozenset((a, b)), 0.0) for b in shared] for a in shared])
    gi.create_fault(name="F1", bus=rn.fault_bus, network=net)
    return net


def solve(net: gi.Network, waves: Mapping[str, object], *, t_end: float, dt: float, solver: str, **options):
    """
    Run a transient study and collect what it warns about.

    Parameters
    ----------
    net : gi.Network
        A network with the fault ``"F1"``.
    waves : mapping of str to callable
        Waveform per source.
    t_end, dt : float
        Time grid.
    solver : str
        ``"fft"`` or ``"state_space"``.
    **options
        Passed on to :meth:`groundinsight.TransientStudy.solve`.

    Returns
    -------
    tuple
        The result with every bus and every branch observed, and the codes of
        the warnings.
    """
    study = gi.TransientStudy(net, fault="F1")
    for source, wave in waves.items():
        study.set_source_waveform(source, wave)
    study.set_observation(buses=list(net.buses), branches=list(net.branches))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = study.solve(t_end=t_end, dt=dt, solver=solver, **options)
    return result, sorted(getattr(w.message, "code", type(w.message).__name__) for w in caught)


def offset_current(t: np.ndarray) -> np.ndarray:
    """1000 A at 50 Hz with the full DC offset, so it starts at zero."""
    return math.sqrt(2.0) * 1000.0 * (np.exp(-np.asarray(t) / 0.045) - np.cos(W50 * np.asarray(t)))


def damped_current(t: np.ndarray) -> np.ndarray:
    """A pulse that dies out within the window, as the FFT solver needs it."""
    return math.sqrt(2.0) * 1000.0 * np.exp(-np.asarray(t) / 0.02) * np.sin(W50 * np.asarray(t))


def emf(t: np.ndarray) -> np.ndarray:
    """11.5 kV at 50 Hz, switched on at a zero crossing: the largest DC offset."""
    return math.sqrt(2.0) * 11547.0 * np.sin(W50 * np.asarray(t))


_STATIONS = {"S": (0.5, None, None), "A": (2.0, None, None), "B": (5.0, None, None), "C": (2.0, None, None)}
_RLC_STATIONS = {"S": (0.5, 3e-3, None), "A": (2.0, None, 40e-6), "B": (5.0, 8e-3, None), "C": (2.0, None, None)}
_CURRENT = [RefSource("Q", "S")]
_VOLTAGE = [RefSource("Q", "S", R=0.5, L=2.0 / W50)]

_FEEDER = [section("L1", "S", "A", 3.0, "cable"), section("L2", "A", "B", 2.0, "large cable"),
           section("L3", "B", "C", 4.0, "cable")]
_RING = _FEEDER + [section("L4", "C", "S", 6.0, "large cable")]
_RING_WITH_LINE = [_FEEDER[0], section("L2", "A", "B", 2.0, "no earth wire"), _FEEDER[2], _RING[3]]
_MESH = [_FEEDER[0], section("L2", "A", "B", 2.0, "earth wire"), section("L3", "B", "C", 4.0, "thin screen"), _RING[3],
         section("L5", "A", "C", 1.5, "thin screen"), section("L6", "S", "A", 3.3, "cable")]

#: What the electrodes do to each other through the soil, in Ohm.
_SOIL = [("S", "A", 0.4), ("A", "B", 1.1), ("S", "B", 0.3), ("A", "C", 0.9), ("B", "C", 1.5), ("S", "C", 0.2)]

CASES: Dict[str, RefNetwork] = {
    "feeder, current": RefNetwork(_STATIONS, _FEEDER, _CURRENT, "C"),
    "ring, current": RefNetwork(_STATIONS, _RING, _CURRENT, "B"),
    "ring with line, current": RefNetwork(_STATIONS, _RING_WITH_LINE, _CURRENT, "B"),
    "mesh, current": RefNetwork(_STATIONS, _MESH, _CURRENT, "B"),
    "mesh with L and C, current": RefNetwork(_RLC_STATIONS, _MESH, _CURRENT, "B"),
    "feeder, voltage": RefNetwork(_STATIONS, _FEEDER, _VOLTAGE, "C"),
    "feeder, resistive voltage": RefNetwork(_STATIONS, _FEEDER, [RefSource("Q", "S", R=2.0)], "C"),
    "ring, voltage": RefNetwork(_STATIONS, _RING, _VOLTAGE, "B"),
    "ring with line, voltage": RefNetwork(_STATIONS, _RING_WITH_LINE, _VOLTAGE, "B"),
    "mesh, both": RefNetwork(_STATIONS, _MESH, _VOLTAGE + [RefSource("P", "C")], "B"),
    "mesh in one soil, current": RefNetwork(_STATIONS, _MESH, _CURRENT, "B", soil=_SOIL),
    "feeder in one soil, voltage": RefNetwork(_STATIONS, _FEEDER, _VOLTAGE, "C", soil=_SOIL),
}


def waves(rn: RefNetwork, current=offset_current) -> List:
    """One waveform per source: ``current`` for a current source, :func:`emf` for a voltage source."""
    return [current if s.R is None else emf for s in rn.sources]

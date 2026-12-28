# tests/_transient_reference.py

"""
Independent reference solver for the transient studies.

Every conductor is an unknown of its own: the current of each shield, of each
phase conductor, of each voltage source and of each inductive electrode, and
the potentials of the earthing nodes and of the phase nodes. Nothing is
reduced or substituted, so nothing :mod:`groundinsight.simulation` derives on
the way to its equations enters here: not the loops of the phase currents, not
the reduced phase impedance ``Z_pp - Z_m**2 / Z_s``, not the elimination of
what has no derivative.

* **Conductors.** Shield and phase conductor of a branch induce a voltage in
  each other, ``u_s = R_s i_s + L_s i_s' + R_m i_p + M i_p'`` and the same with
  the two exchanged and ``R_p``, ``L_p`` for the phase conductor. Branches of
  one trench couple with all their conductors.
* **Electrodes in the same soil.** The electrode ends at a node of its own, the
  soil around it, and the current goes on from there to remote earth. On that
  way the currents of the other electrodes induce nothing, but each of them
  raises the node by its mutual resistance.
* **Nodes.** The phase node of the faulted bus is its earthing node (the
  fault). A source takes its current from the earthing node of its bus and
  drives it into the phase node; a voltage source does so with an EMF behind
  its ``R`` and ``L``.
* **Integration.** The trapezoidal rule on the descriptor system
  ``E x' = F x + G w`` with one inverse. The node equations have no derivative
  and hold at the end of every step.

Currents count from ``from_bus`` to ``to_bus``. The potentials are returned
with the sign of ``gi.run_fault``, whose fault current leaves the earthing
node of the faulted bus; in the equations it enters.

Only NumPy is imported; nothing from ``groundinsight``.
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np


@dataclass(frozen=True)
class RefBranch:
    """
    One branch, ``R`` in Ohm and ``L`` in H over its whole length.

    Attributes
    ----------
    name, from_bus, to_bus : str
        Name and orientation.
    R_s, L_s : float
        Shield with earth return.
    R_m, M : float
        Coupling between shield and phase conductor.
    R_p, L_p : float
        Phase conductor with earth return, without the effect of the shield.
    shield, phase : bool
        Whether the conductor exists.
    """

    name: str
    from_bus: str
    to_bus: str
    R_s: float = 0.0
    L_s: float = 0.0
    R_m: float = 0.0
    M: float = 0.0
    R_p: float = 0.0
    L_p: float = 0.0
    shield: bool = True
    phase: bool = True


@dataclass(frozen=True)
class RefSource:
    """
    A source between the earthing node and the phase node of a bus.

    Attributes
    ----------
    name, bus : str
        Name and place.
    R, L : float or None
        Impedance of a voltage source; ``None`` for a current source.
    """

    name: str
    bus: str
    R: Optional[float] = None
    L: Optional[float] = None


@dataclass(frozen=True)
class RefNetwork:
    """
    A network with one fault.

    Attributes
    ----------
    electrodes : dict of str to tuple of (float, float or None, float or None)
        Resistance and, in parallel to it, inductance and capacitance per bus.
    branches : list of RefBranch
        The branches.
    sources : list of RefSource
        The sources, in the order of the waveforms.
    fault_bus : str
        Where the phase conductor touches the earthing system.
    trench : list of tuple of (str, str, float, float)
        Resistance and inductance between the conductors of two branches that
        share a trench; negative where they count in opposite directions.
    soil : list of tuple of (str, str, float)
        What one ampere from the electrode of one bus raises that of another
        to, in Ohm, every pair once.
    """

    electrodes: Dict[str, Tuple[float, Optional[float], Optional[float]]]
    branches: List[RefBranch]
    sources: List[RefSource]
    fault_bus: str
    trench: List[Tuple[str, str, float, float]] = field(default_factory=list)
    soil: List[Tuple[str, str, float]] = field(default_factory=list)


class _System:
    """
    The descriptor system ``E x' = F x + G w`` of a network.

    Parameters
    ----------
    net : RefNetwork
        The network.
    """

    def __init__(self, net: RefNetwork):
        self.earth = {bus: k for k, bus in enumerate(net.electrodes)}
        nodes = len(self.earth)
        phase = {bus: nodes + k for k, bus in enumerate(b for b in net.electrodes if b != net.fault_bus)}
        phase[net.fault_bus] = self.earth[net.fault_bus]
        shared = sorted({bus for pair in net.soil for bus in pair[:2]})
        around = {bus: 2 * nodes - 1 + k for k, bus in enumerate(shared)}
        nodes_in_all = 2 * nodes - 1 + len(around)
        currents = (
            [("shield", b.name) for b in net.branches if b.shield]
            + [("phase", b.name) for b in net.branches if b.phase]
            + [("electrode", bus) for bus, (_, L, _) in net.electrodes.items() if L is not None]
            + [("source", s.name) for s in net.sources if s.R is not None]
            + [("soil", bus) for bus in around]
        )
        self.current = {key: nodes_in_all + k for k, key in enumerate(currents)}
        size = nodes_in_all + len(currents)
        self.E, self.F, self.G = np.zeros((size, size)), np.zeros((size, size)), np.zeros((size, len(net.sources)))

        for bus, (R, L, C) in net.electrodes.items():
            node, soil = self.earth[bus], around.get(bus)
            ends = {node: 1.0} if soil is None else {node: 1.0, soil: -1.0}
            for a, sign_a in ends.items():
                for b, sign_b in ends.items():
                    self.F[a, b] -= sign_a * sign_b / R
                    self.E[a, b] += sign_a * sign_b * (C or 0.0)
            if L is not None:
                self._conductor(("electrode", bus), node, soil, 0.0, L)
            if soil is not None:
                self._conductor(("soil", bus), soil, None, 0.0, 0.0)
        for first, second, R in net.soil:
            self._couple(("soil", first), ("soil", second), R, 0.0)
        for b in net.branches:
            if b.shield:
                self._conductor(("shield", b.name), self.earth[b.from_bus], self.earth[b.to_bus], b.R_s, b.L_s)
            if b.phase:
                self._conductor(("phase", b.name), phase[b.from_bus], phase[b.to_bus], b.R_p, b.L_p)
            if b.shield and b.phase:
                self._couple(("shield", b.name), ("phase", b.name), b.R_m, b.M)
        for first, second, R, L in net.trench:
            for a in ("shield", "phase"):
                for b in ("shield", "phase"):
                    if (a, first) in self.current and (b, second) in self.current:
                        self._couple((a, first), (b, second), R, L)
        for column, s in enumerate(net.sources):
            if s.R is None:
                self.G[phase[s.bus], column] += 1.0
                self.G[self.earth[s.bus], column] -= 1.0
            else:
                self._conductor(("source", s.name), self.earth[s.bus], phase[s.bus], s.R, s.L or 0.0)
                self.G[self.current[("source", s.name)], column] = 1.0
        for node in phase.values():  # a phase node without a conductor: any potential will do
            if not self.F[node].any():
                self.F[node, node] = -1.0

    def _conductor(self, key: Tuple[str, str], start: int, end: Optional[int], R: float, L: float) -> None:
        """A current from node ``start`` to node ``end`` (``None``: remote earth) through ``R + L d/dt``."""
        row = self.current[key]
        self.F[start, row] -= 1.0
        self.F[row, start] += 1.0
        if end is not None:
            self.F[end, row] += 1.0
            self.F[row, end] -= 1.0
        self.F[row, row] -= R
        self.E[row, row] += L

    def _couple(self, first: Tuple[str, str], second: Tuple[str, str], R: float, L: float) -> None:
        """A mutual resistance and inductance between two currents."""
        i, j = self.current[first], self.current[second]
        self.F[[i, j], [j, i]] -= R
        self.E[[i, j], [j, i]] += L

    def named(self, x: np.ndarray) -> Dict[str, Dict[str, np.ndarray]]:
        """The solution by quantity and element; the potentials with the sign of ``gi.run_fault``."""
        out = {"epr": {bus: -x[..., k] for bus, k in self.earth.items()}, "i_shield": {}, "i_phase": {}, "i_source": {}}
        for (kind, name), k in self.current.items():
            if f"i_{kind}" in out:
                out[f"i_{kind}"][name] = x[..., k]
        return out


def phasor_solve(net: RefNetwork, frequency: float, values: Sequence[complex]) -> Dict[str, Dict[str, complex]]:
    """
    Steady state at one frequency.

    Parameters
    ----------
    net : RefNetwork
        The network.
    frequency : float
        Frequency in Hz.
    values : sequence of complex
        Current or EMF per source.

    Returns
    -------
    dict of str to dict of str to complex
        ``"epr"`` per bus, ``"i_shield"`` and ``"i_phase"`` per branch,
        ``"i_source"`` per voltage source.
    """
    system = _System(net)
    matrix = 2j * np.pi * frequency * system.E - system.F
    return system.named(np.linalg.solve(matrix, system.G @ np.asarray(values, dtype=complex)))


def time_solve(
    net: RefNetwork, t: np.ndarray, waves: Sequence[Callable[[np.ndarray], np.ndarray]]
) -> Dict[str, Dict[str, np.ndarray]]:
    """
    Integrate from rest.

    Parameters
    ----------
    net : RefNetwork
        The network.
    t : numpy.ndarray
        Uniform time grid that starts at 0.
    waves : sequence of callable
        Waveform per source; that of a current source has to start at zero,
        since an inductive network at rest cannot take a step of a current.

    Returns
    -------
    dict of str to dict of str to numpy.ndarray
        As :func:`phasor_solve`, one value per sample.
    """
    system, h = _System(net), t[1] - t[0]
    w = np.column_stack([np.asarray(wave(t), dtype=float) for wave in waves])
    instant = ~system.E.any(axis=1)  # node equations without a capacitance
    before, after = system.E + 0.5 * h * system.F, system.E - 0.5 * h * system.F
    before[instant], after[instant] = 0.0, -system.F[instant]
    drive_before, drive_after = 0.5 * h * system.G, 0.5 * h * system.G
    drive_before[instant], drive_after[instant] = 0.0, system.G[instant]
    step, given = np.linalg.solve(after, before), w[:-1] @ np.linalg.solve(after, drive_before).T
    given += w[1:] @ np.linalg.solve(after, drive_after).T
    x = np.zeros((t.size, system.E.shape[0]))
    for k in range(t.size - 1):
        x[k + 1] = step @ x[k] + given[k]
    return system.named(x)


def steady_phasor(t: np.ndarray, signal: np.ndarray, frequency: float, periods: int = 5) -> complex:
    """
    RMS phasor of a signal over its last whole periods.

    Parameters
    ----------
    t, signal : numpy.ndarray
        Uniform time grid with a whole number of samples per period, samples.
    frequency : float
        Frequency in Hz.
    periods : int
        Number of trailing periods to use.

    Returns
    -------
    complex
        ``U`` such that ``signal ~ Re(sqrt(2) U exp(j w t))``.
    """
    per_period = int(round(1.0 / (frequency * (t[1] - t[0]))))
    if abs(per_period * (t[1] - t[0]) * frequency - 1.0) > 1e-9:
        raise ValueError("the grid must hold a whole number of samples per period")
    last = slice(-per_period * periods, None)
    turning = np.exp(-2j * np.pi * frequency * t[last])
    return complex(np.sqrt(2.0) * np.mean(np.asarray(signal)[last] * turning))

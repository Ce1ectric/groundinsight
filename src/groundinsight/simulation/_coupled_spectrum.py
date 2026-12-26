# simulation/_coupled_spectrum.py
r"""
The shields under the currents of the phase conductors, for the FFT solver.

Internal API: used by :mod:`groundinsight.simulation.transient`; not exported
from ``groundinsight`` and free to change in any release.

**The equations of one frequency.** A phase current ``i_p`` drives the current
``-k i_p`` in the shield next to it, ``k = Z_m / Z_s``. With the phase currents
of :mod:`groundinsight.simulation._phase_network`,
``i_p = P i_source + T i_loop``, the potentials of the earthing system are

$$
Y u = J_0 + J_T\, i_\mathrm{loop},
$$

``J_0`` the injection of the sources and of the shield currents they induce,
``J_T`` the same for one ampere in every loop. Every loop has to satisfy
Kirchhoff's voltage law, with the voltage along a phase conductor
``Z_red i_p + k (u_to - u_from)`` where ``Z_red = Z_pp - Z_m^2/Z_s`` is
``BranchType.phase_impedance_formula``:

$$
\left[T^T Z_\mathrm{red} T + J_T^T Y^{-1} J_T\right] i_\mathrm{loop}
= -\left[T^T Z_\mathrm{red} P\, i_\mathrm{source} + J_T^T Y^{-1} J_0\right].
$$

This is the coupled system of the stationary solver with the phase nodes
eliminated, so a sinusoid that fits the window gives the phasors of
``gi.run_fault``. One factorisation of ``Y`` serves all right-hand sides: a
network without loops costs what it cost without the coupling.

**Trenches.** The branches of a trench couple with all their conductors
(:mod:`groundinsight.trench`): ``1/Z_s``, ``k`` and ``Z_red`` are then matrices
between them.
"""

from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Sequence, Tuple

import numpy as np

from groundinsight.simulation._phase_network import PhaseNetwork
from groundinsight.trench import TrenchGroup, TrenchImpedances


def solve_bins(matrices: np.ndarray, sides: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    Solve a stack of linear systems, leaving out the singular ones.

    A stack with a singular matrix is solved again one by one, so only that
    bin is left at zero. It is commonly the one at 0 Hz of a network without
    a path for direct current to earth; the response then lacks its constant
    component, which such a network cannot have.

    Parameters
    ----------
    matrices : numpy.ndarray
        ``(bins, n, n)``.
    sides : numpy.ndarray
        ``(bins, n, m)``.

    Returns
    -------
    solution : numpy.ndarray
        ``(bins, n, m)``; zero where the matrix is singular.
    solved : numpy.ndarray
        Boolean mask of the bins with a regular matrix.
    """
    solved = np.ones(matrices.shape[0], dtype=bool)
    try:
        return np.linalg.solve(matrices, sides), solved
    except np.linalg.LinAlgError:
        solution = np.zeros(sides.shape, dtype=complex)
        for k in range(matrices.shape[0]):
            try:
                solution[k] = np.linalg.solve(matrices[k], sides[k])
            except np.linalg.LinAlgError:
                solved[k] = False
        return solution, solved


@dataclass(frozen=True)
class Conductors:
    """
    The impedances of the branches over all bins.

    Attributes
    ----------
    rows : dict of str to int
        Position of every branch with a shield in ``network.branches``.
    ends : numpy.ndarray
        Bus index of the two ends of every branch, ``(2, branches)``.
    admittance : callable
        ``admittance(name, bins)``: ``1/Z_s`` of a shield.
    mutual : dict of int to numpy.ndarray
        ``Z_m`` per row, for the shields that couple to a phase current.
    phase : dict of int to numpy.ndarray
        ``Z_red`` per row, for the branches of the loops.
    """

    rows: Dict[str, int]
    ends: np.ndarray
    admittance: Callable[[str, np.ndarray], np.ndarray]
    mutual: Dict[int, np.ndarray]
    phase: Dict[int, np.ndarray]

    def table(self, values: Dict[int, np.ndarray], bins: np.ndarray) -> np.ndarray:
        """Some of the impedances in some bins, ``(bins, branches)``; zero for the other branches."""
        table = np.zeros((bins.size, self.ends.shape[1]), dtype=complex)
        for row, impedance in values.items():
            table[:, row] = impedance[bins]
        return table

    def shields(self, bins: np.ndarray) -> np.ndarray:
        """``1/Z_s`` in some bins, ``(bins, branches)``; zero without a shield."""
        table = np.zeros((bins.size, self.ends.shape[1]), dtype=complex)
        for name, row in self.rows.items():
            table[:, row] = self.admittance(name, bins)
        return table


@dataclass(frozen=True)
class SpectralTrench:
    """
    The branches of one trench over all bins.

    Attributes
    ----------
    rows : numpy.ndarray
        Their positions in ``network.branches``.
    mutual : numpy.ndarray
        Impedances between them, ``(bins, k, k)``.
    change : numpy.ndarray
        What these change in the admittances of the shields, ``(bins, k, k)``.
    """

    rows: np.ndarray
    mutual: np.ndarray
    change: np.ndarray

    @classmethod
    def of(cls, group: TrenchGroup, freqs: np.ndarray, admittance: np.ndarray) -> "SpectralTrench":
        """
        Evaluate one trench on the grid of the FFT.

        Parameters
        ----------
        group : TrenchGroup
            The trench.
        freqs : numpy.ndarray
            The frequencies of the bins in Hz.
        admittance : numpy.ndarray
            ``1/Z_s`` of its branches, ``(bins, k)``; zero without a shield.

        Returns
        -------
        SpectralTrench
            The trench over all bins.

        Raises
        ------
        ValueError
            If the shields are not passive in one of the bins (see
            :class:`~groundinsight.trench.TrenchImpedances`).
        """
        size = group.rows.size
        shield = admittance.T != 0
        impedance = np.divide(1.0, admittance.T, out=np.ones_like(admittance.T), where=shield)
        pairs = TrenchImpedances([replace(group, rows=np.arange(size))], freqs.tolist())
        try:
            change = pairs.shield_changes(impedance, shield).admittance.T.reshape(freqs.size, size, size)
        except ValueError as error:
            raise ValueError(
                f"{error} The FFT solver needs this at every frequency up to 1/(2*dt) = {freqs[-1]:g} Hz; a constant "
                "resistance that fits at 50 Hz is too small above. solver='state_space' reads all values at one "
                "frequency."
            ) from error
        return cls(group.rows, group.mutual_impedance(freqs.tolist()), change)


class CoupledSpectrum:
    """
    The potentials and shield currents of all bins, solved block by block.

    Parameters
    ----------
    phase : PhaseNetwork
        The ways of the phase currents.
    conductors : Conductors
        The impedances of the branches.
    trenches : sequence of SpectralTrench
        The branches that share a trench.
    currents : numpy.ndarray
        Spectrum of every entry of ``phase.current_sources``, ``(sources, bins)``.
    observed : sequence of str
        The shields whose current is kept.

    Attributes
    ----------
    shield_currents : dict of str to numpy.ndarray
        Current of the observed shields from ``from_bus`` to ``to_bus`` in
        the bins solved so far.
    """

    def __init__(
        self, phase: PhaseNetwork, conductors: Conductors, trenches: Sequence[SpectralTrench], currents: np.ndarray,
        observed: Sequence[str],
    ):
        self._phase = phase
        self._conductors = conductors
        self._trenches = trenches
        self._currents = currents
        self.shield_currents = {name: np.zeros(currents.shape[1], dtype=complex) for name in observed}

    def solve(self, matrix: np.ndarray, injection: np.ndarray, bins: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """
        Solve a block of bins.

        Parameters
        ----------
        matrix : numpy.ndarray
            Admittance matrix of electrodes and shields per bin,
            ``(bins, n, n)``; extended in place by what the trenches change.
        injection : numpy.ndarray
            Injection of the sources, ``(bins, n)``.
        bins : numpy.ndarray
            Indices of the bins.

        Returns
        -------
        potentials : numpy.ndarray
            Potential of every bus, ``(bins, n)``.
        solved : numpy.ndarray
            Boolean mask of the bins with a regular matrix; the others are
            left at zero.
        """
        shields, mutual = self._conductors.shields(bins), self._conductors.table(self._conductors.mutual, bins)
        flowing = self._phase_currents(bins)
        induced = (mutual * shields)[:, :, None] * flowing
        for trench in self._trenches:
            rows = trench.rows
            induced[:, rows] = _in_trench(trench, shields, mutual, bins)[1] @ flowing[:, rows]
            self._stamp(matrix, trench, bins)
        sides = self._sides(induced, matrix.shape[1])
        sides[:, :, 0] += injection
        potentials, solved = solve_bins(matrix, sides)

        if self._phase.loops.shape[1]:
            drops = self._drops(flowing, shields, mutual, bins)
            law = drops + np.swapaxes(sides[:, :, 1:], 1, 2) @ potentials
            loop = -solve_bins(law[:, :, 1:], law[:, :, :1])[0]
            potentials = potentials[:, :, :1] + potentials[:, :, 1:] @ loop
            induced = induced[:, :, :1] + induced[:, :, 1:] @ loop
        potentials, induced = potentials[:, :, 0], induced[:, :, 0]
        shield_currents = self._galvanic(potentials, shields, bins) - induced
        for name, kept in self.shield_currents.items():
            kept[bins] = np.where(solved, shield_currents[:, self._conductors.rows[name]], 0.0)
        return potentials, solved

    def _phase_currents(self, bins: np.ndarray) -> np.ndarray:
        """
        Phase current per branch: column 0 of the sources, then one ampere per loop.

        Parameters
        ----------
        bins : numpy.ndarray
            Indices of the bins.

        Returns
        -------
        numpy.ndarray
            ``(bins, branches, 1 + loops)``.
        """
        prescribed, loops = self._phase.prescribed, self._phase.loops
        flowing = np.zeros((bins.size, loops.shape[0], 1 + loops.shape[1]), dtype=complex)
        flowing[:, :, 0] = (prescribed @ self._currents[:, bins]).T
        flowing[:, :, 1:] = loops
        return flowing

    def _sides(self, induced: np.ndarray, buses: int) -> np.ndarray:
        """The injections ``(bins, buses, columns)`` that carry induced shield currents."""
        sides = np.zeros((induced.shape[0], buses, induced.shape[2]), dtype=complex)
        start, end = self._conductors.ends
        for row in np.flatnonzero(induced.any(axis=(0, 2))):
            sides[:, end[row]] += induced[:, row]
            sides[:, start[row]] -= induced[:, row]
        return sides

    def _stamp(self, matrix: np.ndarray, trench: SpectralTrench, bins: np.ndarray) -> None:
        """Add what a trench changes between the shields of its branches to the admittance matrices."""
        start, end = self._conductors.ends[:, trench.rows]
        for i, j in np.ndindex(trench.rows.size, trench.rows.size):
            change = trench.change[bins, i, j]
            matrix[:, end[i], end[j]] += change
            matrix[:, start[i], start[j]] += change
            matrix[:, end[i], start[j]] -= change
            matrix[:, start[i], end[j]] -= change

    def _drops(self, flowing: np.ndarray, shields: np.ndarray, mutual: np.ndarray, bins: np.ndarray) -> np.ndarray:
        """
        The voltage the phase currents drop around every loop, shields at zero volts.

        Parameters
        ----------
        flowing : numpy.ndarray
            :meth:`_phase_currents`.
        shields, mutual : numpy.ndarray
            ``1/Z_s`` and ``Z_m``, ``(bins, branches)``.
        bins : numpy.ndarray
            Indices of the bins.

        Returns
        -------
        numpy.ndarray
            ``T^T Z_red i_p``, ``(bins, loops, columns)``.
        """
        reduced = self._conductors.table(self._conductors.phase, bins)
        drops = reduced[:, :, None] * flowing
        for trench in self._trenches:
            rows = trench.rows
            full = _in_trench(trench, shields, mutual, bins)[2]
            index = np.arange(rows.size)
            full[:, index, index] += reduced[:, rows]
            drops[:, rows] = full @ flowing[:, rows]
        return self._phase.loops.T @ drops

    def _galvanic(self, potentials: np.ndarray, shields: np.ndarray, bins: np.ndarray) -> np.ndarray:
        """The shield currents the potentials drive, ``(bins, branches)``."""
        start, end = self._conductors.ends
        along = potentials[:, end] - potentials[:, start]
        currents = shields * along
        for trench in self._trenches:
            currents[:, trench.rows] += (trench.change[bins] @ along[:, trench.rows, None])[:, :, 0]
        return currents


def _in_trench(
    trench: SpectralTrench, shields: np.ndarray, mutual: np.ndarray, bins: np.ndarray
) -> List[np.ndarray]:
    """
    The matrices of the branches of a trench, ``(bins, k, k)`` each.

    Parameters
    ----------
    trench : SpectralTrench
        The trench.
    shields, mutual : numpy.ndarray
        ``1/Z_s`` and ``Z_m`` of all branches, ``(bins, branches)``.
    bins : numpy.ndarray
        Indices of the bins.

    Returns
    -------
    list of numpy.ndarray
        The admittances ``Y`` between the shields, the shield currents
        ``K = Y Z_sp`` one ampere in the phase conductors induces, and what
        the trench adds to the diagonal matrix of ``Z_red``.
    """
    y, z_m = shields[:, trench.rows], mutual[:, trench.rows]
    diagonal = np.arange(trench.rows.size)
    admittance = trench.change[bins]
    admittance[:, diagonal, diagonal] += y
    crossing = trench.mutual[bins]
    crossing[:, diagonal, diagonal] += z_m
    induced = admittance @ crossing
    series = trench.mutual[bins] - np.swapaxes(crossing, 1, 2) @ induced
    series[:, diagonal, diagonal] += z_m**2 * y
    return [admittance, induced, series]

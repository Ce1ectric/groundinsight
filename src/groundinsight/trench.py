# groundinsight/trench.py
r"""
Inductive coupling between branches that lie in the same trench.

**What is modelled.** A conductor with earth return induces a voltage in every
conductor that runs parallel to it. Between the phase conductor and the shield
of one cable the branch type carries this coupling as its mutual impedance.
Between two cables it follows from how they are laid: axes 0.07 to 0.5 m apart
are close together compared with the depth of the earth return (about 900 m at
50 Hz and 100 Ohm*m), so cables of one trench couple almost as strongly as a
phase conductor couples to its own shield. The current of the faulted cable
then drives a current in the shields next to it, and both change the earth
potential rise and the earthing impedance.

**The impedance.** For two conductors at the distance ``d`` that run parallel
over the length ``l`` in soil of the specific resistance ``rho``,

$$
Z_M = l\,\frac{\rho}{\pi d^2}\left[1 - x\,K_1(x)\right], \qquad
x = d\,\sqrt{\frac{j\omega\mu_0}{\rho}},
$$

Carson's integral with both conductors at the surface of the earth, in closed
form (``K_1`` is a modified Bessel function). Close together this is the term
the cable types of the library use, ``pi^2 1e-4 f + j 4 pi 1e-4 f
ln(658 sqrt(rho/f)/d)`` Ohm/km; unlike the logarithm it also holds far apart,
where it goes to zero. A burial depth of about 1 m changes it by less than
0.2 % at 50 Hz (Pollaczek's integral, 10 to 1000 Ohm*m). The same ``Z_M`` acts
between shield and shield, phase conductor and shield, and phase conductor and
phase conductor: the distance of the axes is large against the size of a
cable. With ``M`` the matrix of these impedances the voltages along the
branches of a trench are

$$
\Delta u_s = Z_s i_s + Z_m i_p + M (i_s + i_p), \qquad
\Delta u_p = Z_{pp} i_p + Z_m i_s + M (i_s + i_p).
$$

**What the user gives.** Four values per branch describe where it lies, seen
from above: the name of the trench, the position of the cable axis across it
(``trench_position_m``), and the section it occupies along it
(``trench_start_km``, ``trench_length_km``). The distance of two branches is
the difference of their positions, their common length the overlap of their
sections. The fifth, ``trench_start_bus``, says which end of the branch lies
at the beginning of its section, and with it whether two branches run in the
same or in opposite directions. The defaults describe the usual case, cables
that leave one station together and share the trench over their whole length.
A list of coupled pairs with a distance each was rejected: it grows with the
square of the number of cables, and it can contradict itself.

**Limits.** The branches of a trench are parallel straight conductors; what
lies outside the common section does not couple. The transient solvers leave
the coupling between branches out and say so (``TRANSIENT_WITHOUT_TRENCH``).

:func:`trench_couplings` is the public table; :func:`trench_groups` and
:class:`TrenchImpedances` are what the solver reads.
"""

import cmath
import logging
import math
from dataclasses import dataclass
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

import numpy as np
import polars as pl
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
from scipy.special import kv

from .models.core_models import Branch, Network

logger = logging.getLogger(__name__)

__all__ = ["TRENCH_COUPLINGS_SCHEMA", "trench_couplings"]

#: Column layout of :func:`trench_couplings`.
TRENCH_COUPLINGS_SCHEMA: Dict[str, Any] = {
    "trench": pl.String,
    "branch_a": pl.String,
    "branch_b": pl.String,
    "distance_m": pl.Float64,
    "common_length_km": pl.Float64,
    "same_direction": pl.Boolean,
    "frequency_Hz": pl.Float64,
    "Z_M_Ohm": pl.Float64,
    "Z_M_degree": pl.Float64,
}

#: Magnetic constant in H/m.
_MU_0 = 4e-7 * math.pi
#: Common lengths below this value in km are rounding of sections that only touch.
_SHORTEST_OVERLAP_KM = 1e-9
#: Relative slack for a section as long as its branch, written with rounded numbers.
_LENGTH_SLACK = 1e-9
#: How far below zero, relative to the largest entry, rounding may put an eigenvalue.
_EIGENVALUE_SLACK = 1e-9


# ---------------------------------------------------------------------------
# the impedance
# ---------------------------------------------------------------------------


def _mutual_impedance_per_km(distance_m: Any, rho: Any, frequency: Any) -> np.ndarray:
    """
    Mutual impedance of two parallel conductors with earth return, in Ohm/km.

    The formula of the module docstring. ``1 - x K_1(x)`` loses its digits
    for small ``x`` -- 0.2 m at 50 Hz is ``|x| = 4e-4`` -- so the power series
    of ``K_1`` is summed for ``|x| < 2``, where 13 terms give all of them.

    Parameters
    ----------
    distance_m : float or numpy.ndarray
        Distance of the axes in m, greater than zero.
    rho : float or numpy.ndarray
        Specific earth resistance in Ohm*m, greater than zero.
    frequency : float or numpy.ndarray
        Frequency in Hz; 0 Hz induces nothing.

    Returns
    -------
    numpy.ndarray
        Complex impedance, in the shape the three arguments broadcast to.
    """
    d, soil, f = (np.atleast_1d(v) for v in np.broadcast_arrays(*map(np.asarray, (distance_m, rho, frequency))))
    x = d * np.sqrt(2j * math.pi * f * _MU_0 / soil)
    per_metre = np.zeros(x.shape, dtype=complex)

    near = (f > 0) & (np.abs(x) < 2.0)
    t, log_term = x[near] ** 2 / 4.0, 2.0 * np.log(2.0 / x[near])
    total, factor = np.zeros(t.shape, dtype=complex), np.ones(t.shape, dtype=complex)
    digamma = -np.euler_gamma  # of k + 1; that of k + 2 is 1/(k + 1) more
    for k in range(13):
        total += factor * (log_term + 2.0 * digamma + 1.0 / (k + 1))
        factor *= t / ((k + 1) * (k + 2))
        digamma += 1.0 / (k + 1)
    per_metre[near] = 0.5j * f[near] * _MU_0 * total

    far = (f > 0) & ~near
    per_metre[far] = soil[far] / (math.pi * d[far] ** 2) * (1.0 - x[far] * kv(1, x[far]))
    return (1e3 * per_metre).reshape(np.broadcast(distance_m, rho, frequency).shape)


# ---------------------------------------------------------------------------
# the definition of a trench
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrenchGroup:
    """
    Branches that share a trench, each coupled to the others directly or through a third.

    Internal API: built by :func:`trench_groups`; not exported from
    ``groundinsight`` and free to change in any release.

    Attributes
    ----------
    name : str
        The trench.
    branches : tuple of str
        The branches, in network order.
    rows : numpy.ndarray
        Their positions in ``network.branches``.
    direction : numpy.ndarray
        ``+1`` for a branch that runs along the trench from its ``from_bus``
        to its ``to_bus``, ``-1`` for one that runs the other way.
    distance_m : numpy.ndarray
        Distance of the axes of every pair.
    common_km : numpy.ndarray
        Common length of every pair; zero on the diagonal.
    rho : numpy.ndarray
        Specific earth resistance of every pair in Ohm*m: the geometric mean
        of the values of the two branches.
    """

    name: str
    branches: Tuple[str, ...]
    rows: np.ndarray
    direction: np.ndarray
    distance_m: np.ndarray
    common_km: np.ndarray
    rho: np.ndarray

    def mutual_impedance(self, frequencies: Sequence[float]) -> np.ndarray:
        """
        The impedances between the branches, counted from ``from_bus`` to ``to_bus``.

        Parameters
        ----------
        frequencies : sequence of float
            Frequencies in Hz.

        Returns
        -------
        numpy.ndarray
            Complex array ``(frequencies, branches, branches)`` in Ohm:
            symmetric, zero on the diagonal, negative between branches that
            run in opposite directions.
        """
        size = self.rows.size
        matrix = np.zeros((len(frequencies), size, size), dtype=complex)
        pairs = self.common_km > 0
        per_km = _mutual_impedance_per_km(
            self.distance_m[pairs], self.rho[pairs], np.asarray(frequencies, dtype=float)[:, None]
        )
        sign = np.multiply.outer(self.direction, self.direction)[pairs]
        matrix[:, pairs] = per_km * self.common_km[pairs] * sign
        return matrix


#: The branches of one trench with their positions in ``network.branches``.
Members = List[Tuple[int, Branch]]


def _takes_part(network: Network, branch: Branch) -> bool:
    """Whether a branch exists in the solve: active, between two active buses."""
    ends = (network.buses.get(branch.from_bus), network.buses.get(branch.to_bus))
    return bool(branch.active) and all(bus is not None and bus.active for bus in ends)


def trench_members(network: Network) -> Dict[str, Members]:
    """
    The branches of every trench that take part in the solve.

    Internal API: used by :func:`trench_groups` and
    :func:`groundinsight.check_network`; not exported from ``groundinsight``
    and free to change in any release.

    Parameters
    ----------
    network : Network
        The network.

    Returns
    -------
    dict of str to list of tuple
        Per trench the branches and their positions in ``network.branches``,
        without inactive ones and those at an inactive bus.
    """
    members: Dict[str, Members] = {}
    for row, branch in enumerate(network.branches.values()):
        if branch.trench is not None and _takes_part(network, branch):
            members.setdefault(branch.trench, []).append((row, branch))
    return members


def trench_groups(network: Network) -> List[TrenchGroup]:
    """
    The trenches of a network, as the solver reads them.

    Internal API: used by
    :class:`~groundinsight.electrical_network.ElectricalNetwork` and the
    transient study; not exported from ``groundinsight`` and free to change
    in any release.

    Branches that take no part in the solve -- inactive, or at an inactive
    bus -- are left out, and so is a branch that shares its section with no
    other one: it is solved like a branch without a trench.

    Parameters
    ----------
    network : Network
        The network.

    Returns
    -------
    list of TrenchGroup
        Empty for a network without trenches.

    Raises
    ------
    ValueError
        If the values of the branches of a trench are missing, contradict
        each other or do not fit the branch. The message names the branch.
    """
    return [group for name, members in trench_members(network).items() for group in groups_in_trench(name, members)]


def common_lengths(branches: List[Branch]) -> np.ndarray:
    """
    The length every two branches of a trench share.

    Internal API: used by :func:`groups_in_trench` and
    :func:`groundinsight.check_network`; not exported from ``groundinsight``
    and free to change in any release.

    Parameters
    ----------
    branches : list of Branch
        Branches of one trench.

    Returns
    -------
    numpy.ndarray
        Overlap of the sections of every pair in km, zero on the diagonal.
    """
    start = np.array([branch.trench_start_km or 0.0 for branch in branches])
    end = start + [branch.length if branch.trench_length_km is None else branch.trench_length_km for branch in branches]
    common = np.minimum.outer(end, end) - np.maximum.outer(start, start)
    common[common < _SHORTEST_OVERLAP_KM] = 0.0
    np.fill_diagonal(common, 0.0)
    return common


def groups_in_trench(name: str, members: Members) -> List[TrenchGroup]:
    """
    The branches of one trench, split where no common length links them.

    Internal API: used by :func:`trench_groups` and
    :func:`groundinsight.check_network`; not exported from ``groundinsight``
    and free to change in any release.

    Parameters
    ----------
    name : str
        The trench.
    members : list of tuple
        Its entry of :func:`trench_members`.

    Returns
    -------
    list of TrenchGroup
        One per set of at least two branches linked by common lengths, so
        none for a branch on its own.

    Raises
    ------
    ValueError
        As :func:`trench_groups`.
    """
    if len(members) < 2:
        return []
    rows, branches = np.array([row for row, _ in members]), [branch for _, branch in members]
    positions = np.array([_position(name, branch, branches) for branch in branches])
    direction = _directions(name, branches)
    soil = np.sqrt([_soil(name, branch) for branch in branches])
    for branch in branches:
        _refuse_more_than_the_branch(name, branch)
    common = common_lengths(branches)
    distance = np.abs(np.subtract.outer(positions, positions))
    _refuse_one_place_for_two(name, branches, distance, common)

    count, labels = connected_components(csr_matrix(common > 0), directed=False)
    groups = []
    for label in range(count):
        index = np.flatnonzero(labels == label)
        if index.size > 1:
            pairs = np.ix_(index, index)
            groups.append(TrenchGroup(
                name=name, branches=tuple(branches[i].name for i in index), rows=rows[index],
                direction=direction[index], distance_m=distance[pairs], common_km=common[pairs],
                rho=np.multiply.outer(soil, soil)[pairs],
            ))
    return groups


def _position(name: str, branch: Branch, branches: List[Branch]) -> float:
    """The position of a branch across the trench; refuses a missing one."""
    if branch.trench_position_m is None:
        others = ", ".join(repr(b.name) for b in branches if b is not branch)
        raise ValueError(
            f"Branch '{branch.name}' lies in trench '{name}' with {others}, but has no trench_position_m. "
            "The position of the cable axis across the trench, in m from a line all its branches "
            "share, gives the distances between them, and the coupling depends on those: set it, "
            "e.g. to 0.0, 0.2 and 0.4 for three cables 0.2 m apart."
        )
    return branch.trench_position_m


def _refuse_more_than_the_branch(name: str, branch: Branch) -> None:
    """Refuse a section longer than the branch."""
    length = branch.trench_length_km
    if length is not None and length > branch.length * (1.0 + _LENGTH_SLACK):
        raise ValueError(
            f"Branch '{branch.name}' is {branch.length:g} km long and cannot lie in trench '{name}' over "
            f"trench_length_km = {length:g} km. Give the length of the part that lies in the trench, or "
            "leave the value out for a branch that lies in it from end to end."
        )


def _soil(name: str, branch: Branch) -> float:
    """Specific earth resistance of a branch; refuses one the earth return cannot have."""
    rho = branch.specific_earth_resistance
    if not (math.isfinite(rho) and rho > 0):
        raise ValueError(
            f"Branch '{branch.name}' in trench '{name}' has the specific earth resistance {rho!r} Ohm*m. "
            "The coupling between the branches of a trench has the earth as return and needs a "
            "finite value greater than zero."
        )
    return rho


def _possible_starts(name: str, branch: Branch) -> Set[str]:
    """The ends of a branch that can lie at the beginning of its section; refuses another bus."""
    ends, start = {branch.from_bus, branch.to_bus}, branch.trench_start_bus
    if start is None:
        return ends
    if start not in ends:
        raise ValueError(
            f"Branch '{branch.name}' joins '{branch.from_bus}' and '{branch.to_bus}'; its "
            f"trench_start_bus '{start}' is neither of them. It is the end of the branch that lies "
            f"at the beginning of its section of trench '{name}'."
        )
    return {start}


def _common_station(name: str, branches: List[Branch], shared: Set[str]) -> Optional[str]:
    """
    The bus at which the branches without a ``trench_start_bus`` enter the trench.

    Parameters
    ----------
    name : str
        The trench.
    branches : list of Branch
        Its branches.
    shared : set of str
        The buses every branch can start at.

    Returns
    -------
    str or None
        ``None`` if every branch names its own.

    Raises
    ------
    ValueError
        If a branch names none and the branches have no bus in common.
    """
    for bus in (branches[0].from_bus, branches[0].to_bus):
        if bus in shared:
            return bus
    undirected = [branch.name for branch in branches if branch.trench_start_bus is None]
    if undirected:
        raise ValueError(
            f"The branches of trench '{name}' have no bus in common, so the direction in which "
            f"{', '.join(map(repr, undirected))} run through it is not known. Set trench_start_bus of "
            "every branch of the trench: the end that lies at the beginning of its section. The sign "
            "of the coupling depends on it."
        )
    return None


def _directions(name: str, branches: List[Branch]) -> np.ndarray:
    """
    Whether each branch runs along the trench from ``from_bus`` to ``to_bus``.

    ``trench_start_bus`` says which end lies at the beginning of the section.
    Without it, it is the bus all branches of the trench have in common --
    the station they leave together. Two cables between the same two
    stations have both in common; then either end gives the same coupling.

    Parameters
    ----------
    name : str
        The trench.
    branches : list of Branch
        Its branches.

    Returns
    -------
    numpy.ndarray
        ``+1.0`` or ``-1.0`` per branch.
    """
    shared = set.intersection(*(_possible_starts(name, branch) for branch in branches))
    station = _common_station(name, branches, shared)
    forward = [(branch.trench_start_bus or station) == branch.from_bus for branch in branches]
    return np.where(forward, 1.0, -1.0)


def _refuse_one_place_for_two(name: str, branches: List[Branch], distance: np.ndarray, common: np.ndarray) -> None:
    """Refuse two branches with the same position in a common section."""
    same = np.argwhere(np.triu((common > 0) & (distance == 0)))
    if same.size:
        first, second = (branches[i] for i in same[0])
        raise ValueError(
            f"Branches '{first.name}' and '{second.name}' lie at the same position "
            f"({first.trench_position_m:g} m) of trench '{name}' over "
            f"{common[tuple(same[0])]:g} km. Give them different values of trench_position_m; if they "
            "follow one another along the trench, give the later one its trench_start_km."
        )


# ---------------------------------------------------------------------------
# what the solver computes with
# ---------------------------------------------------------------------------


class ConductorPairs(NamedTuple):
    """
    Admittances between pairs of conductors, one entry per ordered pair.

    Internal API: returned by :class:`TrenchImpedances`; not exported from
    ``groundinsight`` and free to change in any release.

    Attributes
    ----------
    first, second : numpy.ndarray
        The two conductors.
    admittance : numpy.ndarray
        The current in ``first`` per volt along ``second``, in S; with one
        column per frequency where the pairs hold for all of them.
    """

    first: np.ndarray
    second: np.ndarray
    admittance: np.ndarray


def _admittance_change(own: np.ndarray, mutual: np.ndarray) -> np.ndarray:
    """
    ``(own + mutual)^-1 - own^-1`` for symmetric matrices, without cancellation.

    Written as ``-(own + mutual)^-1 mutual own^-1``, so a weak coupling gives
    a small change with all its digits instead of the difference of two
    nearly equal inverses.

    Parameters
    ----------
    own : numpy.ndarray
        Impedances without the coupling, ``(..., n, n)``.
    mutual : numpy.ndarray
        Impedances of the coupling, same shape.

    Returns
    -------
    numpy.ndarray
        The change, symmetric to the last bit.
    """
    change = -np.linalg.solve(own + mutual, mutual @ np.linalg.inv(own))
    return 0.5 * (change + np.swapaxes(change, -1, -2))


class TrenchImpedances:
    """
    The trenches of one assembly: impedances and admittances in the rows of the solver.

    Internal API: used by
    :class:`~groundinsight.electrical_network.ElectricalNetwork`; not
    exported from ``groundinsight`` and free to change in any release.

    The solver keeps the admittances of the uncoupled branches as they are
    and adds what the trenches change, pair by pair. A network without a
    trench has no pair and is solved bit for bit as before.

    Parameters
    ----------
    groups : list of TrenchGroup
        The trenches of the network.
    frequencies : sequence of float
        The network frequencies.
    """

    def __init__(self, groups: List[TrenchGroup], frequencies: Sequence[float]):
        self.frequencies = [float(f) for f in frequencies]
        self.groups = groups
        self._mutual = [group.mutual_impedance(self.frequencies) for group in groups]
        none = np.zeros(0, dtype=np.int64)
        self._first = np.concatenate([none] + [np.repeat(g.rows, g.rows.size) for g in groups])
        self._second = np.concatenate([none] + [np.tile(g.rows, g.rows.size) for g in groups])
        self._pair_mutual = self._per_pair(self._mutual)

    def _per_pair(self, blocks: List[np.ndarray]) -> np.ndarray:
        """Matrices ``(F, k, k)`` of all groups as one row per ordered pair, ``(pairs, F)``."""
        rows = [np.zeros((0, len(self.frequencies)), dtype=complex)]
        return np.concatenate(rows + [block.reshape(len(self.frequencies), -1).T for block in blocks])

    def shield_changes(self, z_shield: np.ndarray, usable: np.ndarray) -> ConductorPairs:
        """
        What the trenches change in the admittances of the shields.

        The shields of a group have the impedance matrix ``diag(Z_s) + M``.
        Its inverse replaces the admittances ``1/Z_s``; the difference is
        returned.

        Parameters
        ----------
        z_shield : numpy.ndarray
            Self impedance per branch and frequency.
        usable : numpy.ndarray
            Where a shield exists: a grounding conductor with a finite
            impedance. Zero is returned for the other branches.

        Returns
        -------
        ConductorPairs
            Conductors are branch rows, the admittance has one column per
            frequency.

        Raises
        ------
        ValueError
            If the shields could then give off power: the coupling is
            stronger than their self impedances allow.
        """
        changes = []
        for group, mutual in zip(self.groups, self._mutual, strict=True):
            present = usable[group.rows].T
            coupling = mutual * (present[:, :, None] & present[:, None, :])
            own = np.where(present, z_shield[group.rows].T, 1.0)[:, :, None] * np.eye(group.rows.size)
            self._refuse_active_shields(group, own + coupling)
            changes.append(_admittance_change(own, coupling))
        return ConductorPairs(self._first, self._second, self._per_pair(changes))

    def _refuse_active_shields(self, group: TrenchGroup, impedance: np.ndarray) -> None:
        """
        Refuse shields whose coupling exceeds their self impedances.

        The matrix of passive conductors has a positive semidefinite real
        part (losses) and imaginary part (stored energy). A self impedance
        that is not that of a loop with earth return -- a value of the metal
        alone, say -- breaks this next to a coupling that is.

        Parameters
        ----------
        group : TrenchGroup
            The trench.
        impedance : numpy.ndarray
            Impedance matrix of its shields per frequency.

        Raises
        ------
        ValueError
            Naming the two branches with the strongest coupling.
        """
        for part, quantity in ((impedance.real, "resistance"), (impedance.imag, "reactance")):
            scale = np.abs(part).max(axis=(1, 2))
            broken = np.linalg.eigvalsh(part)[:, 0] < -_EIGENVALUE_SLACK * scale
            if not broken.any():
                continue
            column = int(np.flatnonzero(broken)[0])
            matrix = part[column]
            own = np.sqrt(np.maximum(np.diag(matrix), 0.0))
            ratio = np.abs(np.triu(matrix, 1)) / np.maximum(np.multiply.outer(own, own), np.finfo(float).tiny)
            first, second = np.unravel_index(int(ratio.argmax()), ratio.shape)
            raise ValueError(
                f"Trench '{group.name}': at {self.frequencies[column]:g} Hz the mutual {quantity} of branches "
                f"'{group.branches[first]}' and '{group.branches[second]}' is "
                f"{abs(matrix[first, second]):.4g} Ohm over {group.common_km[first, second]:g} km at "
                f"{group.distance_m[first, second]:g} m, more than their self impedances allow "
                f"({matrix[first, first]:.4g} and {matrix[second, second]:.4g} Ohm). The self impedance of "
                "a branch in a trench has to be that of the loop conductor-earth, as in the types of "
                "the library: resistance pi**2*1e-4*f and reactance 4*pi*1e-4*f*log(658*sqrt(rho/f)/r) "
                "Ohm/km of the earth return included. Check the branch type and trench_position_m."
            )

    def induced(self, column: int, i_phase: np.ndarray) -> np.ndarray:
        """
        The voltage the phase currents of a trench induce along its branches.

        Parameters
        ----------
        column : int
            Frequency column.
        i_phase : numpy.ndarray
            Phase current per branch, from ``from_bus`` to ``to_bus``.

        Returns
        -------
        numpy.ndarray
            ``M i_p`` per branch, in V; without the branch's own mutual
            impedance.
        """
        voltage = np.zeros(i_phase.size, dtype=complex)
        np.add.at(voltage, self._first, self._pair_mutual[:, column] * i_phase[self._second])
        return voltage

    def conductor_changes(
        self, column: int, z_shield: np.ndarray, z_mutual: np.ndarray, y_phase: np.ndarray, usable: np.ndarray
    ) -> ConductorPairs:
        """
        What the trenches change in the admittances of shields and phase conductors.

        The coupled system of the solver treats a branch as two conductors
        with the impedances ``Z_s``, ``Z_m`` and ``Z_pp = 1/y_phase +
        Z_m^2/Z_s``. In a trench ``M`` acts between all conductors of
        different branches.

        Parameters
        ----------
        column : int
            Frequency column.
        z_shield, z_mutual : numpy.ndarray
            Self and mutual impedance per branch.
        y_phase : numpy.ndarray
            Phase admittance per branch; zero for a phase conductor that is
            open or carries no fault current.
        usable : numpy.ndarray
            Where a shield exists.

        Returns
        -------
        ConductorPairs
            Conductor ``b`` is the shield of branch row ``b``, conductor
            ``branches + b`` its phase conductor.
        """
        first, second, admittance = [np.zeros(0, dtype=np.int64)], [np.zeros(0, dtype=np.int64)], [np.zeros(0, complex)]
        for group, mutual in zip(self.groups, self._mutual, strict=True):
            shield, phase = usable[group.rows], y_phase[group.rows] != 0
            z_s = np.where(shield, z_shield[group.rows], 1.0)
            z_m = np.where(shield & phase, z_mutual[group.rows], 0.0)
            z_pp = 1.0 / np.where(phase, y_phase[group.rows], 1.0) + z_m**2 / z_s
            own = np.block([[np.diag(z_s), np.diag(z_m)], [np.diag(z_m), np.diag(z_pp)]])
            present = np.concatenate([shield, phase])
            coupling = np.tile(mutual[column], (2, 2)) * np.multiply.outer(present, present)
            conductors = np.concatenate([group.rows, group.rows + z_shield.size])
            first.append(np.repeat(conductors, conductors.size))
            second.append(np.tile(conductors, conductors.size))
            admittance.append(_admittance_change(own, coupling).ravel())
        return ConductorPairs(np.concatenate(first), np.concatenate(second), np.concatenate(admittance))


# ---------------------------------------------------------------------------
# the public table
# ---------------------------------------------------------------------------


def trench_couplings(network: Network) -> pl.DataFrame:
    r"""
    The coupled pairs of branches of every trench, as the solver uses them.

    Read it to check an input: which branches couple, at which distance, over
    which length, and whether they run in the same direction.

    Parameters
    ----------
    network : Network
        The network; it need not be solved.

    Returns
    -------
    polars.DataFrame
        One row per trench, pair of branches and frequency
        (:data:`TRENCH_COUPLINGS_SCHEMA`), empty without trenches:

        - ``trench``, ``branch_a``, ``branch_b``;
        - ``distance_m`` -- distance of the two cable axes;
        - ``common_length_km`` -- length over which both lie in the trench;
        - ``same_direction`` -- ``True`` if both run along the trench from
          ``from_bus`` to ``to_bus`` or both the other way; ``False`` if they
          run in opposite directions, and a current from ``from_bus`` to
          ``to_bus`` in one induces the opposite voltage in the other;
        - ``frequency_Hz``;
        - ``Z_M_Ohm``, ``Z_M_degree`` -- the mutual impedance over the common
          length, for currents in the same direction along the trench; 0 Ohm
          at 0 Hz.

        Inactive branches, branches at an inactive bus and pairs without a
        common length are left out.

    Raises
    ------
    ValueError
        If the values of the branches of a trench are missing or contradict
        each other.

    Examples
    --------
    Two cables leave the substation side by side; the second one is 3 km
    long and shares the trench over the first 2 km.

    >>> import groundinsight as gi
    >>> station = gi.BusType(name="station", system_type="MV", voltage_level=20.0, impedance_formula="2")
    >>> cable = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
    >>> net = gi.create_network(name="feeders", frequencies=[50.0])
    >>> for bus in ("UW", "A", "B"):
    ...     _ = gi.create_bus(name=bus, type=station, network=net)
    >>> _ = gi.create_branch(name="UW-A", type=cable, from_bus="UW", to_bus="A", length=2.0, network=net,
    ...                      trench="T1", trench_position_m=0.0)
    >>> _ = gi.create_branch(name="UW-B", type=cable, from_bus="UW", to_bus="B", length=3.0, network=net,
    ...                      trench="T1", trench_position_m=0.2, trench_length_km=2.0)
    >>> pair = gi.trench_couplings(net).row(0, named=True)
    >>> pair["branch_a"], pair["branch_b"], pair["distance_m"], pair["common_length_km"], pair["same_direction"]
    ('UW-A', 'UW-B', 0.2, 2.0, True)
    >>> round(pair["Z_M_Ohm"], 3), round(pair["Z_M_degree"], 1)
    (1.066, 84.7)
    """
    rows: List[List[Any]] = []
    frequencies = [float(f) for f in network.frequencies]
    for group in trench_groups(network):
        impedance = group.mutual_impedance(frequencies)
        for a, b in np.argwhere(np.triu(group.common_km > 0)).tolist():
            same = bool(group.direction[a] == group.direction[b])
            for column, frequency in enumerate(frequencies):
                value = complex(impedance[column, a, b]) * (1 if same else -1)
                rows.append([
                    group.name, group.branches[a], group.branches[b], float(group.distance_m[a, b]),
                    float(group.common_km[a, b]), same, frequency, abs(value),
                    math.degrees(cmath.phase(value)) if value else 0.0,
                ])
    return pl.DataFrame(rows, schema=TRENCH_COUPLINGS_SCHEMA, orient="row")

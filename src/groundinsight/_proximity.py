# _proximity.py

r"""
Electrodes that stand so close together that they influence each other through the soil.

**The assumption.** Every bus is tied to remote earth by an impedance of its
own. That is right as long as the electrodes stand far apart. Closer together,
the current of each of them raises the potential of the soil at the others,
and the earthing impedance is higher than the network says. The field in the
soil is the business of a field program such as groundfield, whose result the
network takes over (:mod:`groundinsight.models.electrode_coupling`). What the
network can tell is where its own assumption fails, and that is what this module
does.

**The estimate.** Electrodes far apart against their own size have the mutual
resistance

$$
M_{ij} = \frac{\rho}{2\pi L_{ij}},
$$

the potential that one ampere into the one brings to the other. To first order
the mutual resistances change the earthing impedance and the potential of the
fault bus by

$$
\Delta Z_E = \sum_{i \neq j} p_i\,M_{ij}\,p_j, \qquad
\Delta U_E = \sum_{i \neq j} p_i\,M_{ij}\,I_j,
$$

the derivative of the nodal solution with respect to the ``M_ij``. Here ``p``
are the currents of the electrodes for one ampere into the fault bus, the
solution that gives ``Z_E``, and ``I`` those of the fault. In words: the
neighbours raise the potential at every electrode, and ``Z_E`` rises by the
mean of that, weighted with the currents. An electrode that carries nothing
counts for nothing, however close it stands, which a rule about distances
alone cannot say.

**The input.** ``L`` is the shortest way along the lines of the network, in
service or not: a line keeps its length when it is switched off. For ``rho``
every electrode takes the highest of the values given for its bus and for the
branches that end there, a pair the geometric mean of the two. Far from an
electrode its current runs deep, as the earth return of a line does, so the
resistivity of the branches describes the soil that counts here; that of a bus
often describes the upper layer.

**When it is reported.** ``Z_E`` decides, because its change is the plain
measure of how much the electrodes do to each other: it does not depend on
where the fault current comes from. An estimate from :data:`RECORDED_FROM` on
is recorded with the result, from :data:`WARNED_FROM` on it is a warning. The
two are apart because the estimate is mostly too low: a line is longer than
the straight way, and layers of the soil carry the influence further.

**What the network already has.** Electrodes of a coupling
(:mod:`groundinsight.models.electrode_coupling`) are not looked at a second
time, and the currents ``p`` and ``I`` contain what they do to each other. A
pair of electrodes of which one stands outside is estimated as before.

**Limits.** An electrode that no line leads to is not seen. Where the influence
is strong, the first order overstates it.
"""

import contextlib
import contextvars
import math
from typing import TYPE_CHECKING, Dict, Iterator, List, NamedTuple, Optional, Tuple

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, depth_first_order, dijkstra

from .diagnostics import ModelAssumptionWarning, emit, listed, note

if TYPE_CHECKING:
    from .electrical_network import ElectricalNetwork
    from .models.core_models import Network

__all__ = [
    "RECORDED_FROM", "WARNED_FROM", "ProximityCase", "SoilCoupling", "proximity_cases", "report_proximity",
    "report_proximity_at", "report_worst_case",
]

#: Estimated relative change of ``Z_E`` from which on it is recorded with the result.
RECORDED_FROM = 0.02
#: Estimated relative change of ``Z_E`` from which on it is a warning.
WARNED_FROM = 0.05
#: What the electrodes that a message does not name may add to ``Z_E`` or ``U_E``.
_UNNAMED = 0.0025
#: An electrode with less than this share of the largest current does not count.
_NEGLIGIBLE = 1e-3
#: Of a pair of electrodes at least one has to be among this many with the
#: largest currents to be added up; the other pairs are extrapolated.
_LEADING = 100
#: Mutual resistances that are kept for the next fault locations, 40 MB.
_KEPT = 10_000_000
#: Mutual resistances that are calculated in one go.
_AT_ONCE = 1_000_000


class SoilCoupling:
    """
    The influence of the electrodes of a network on each other.

    Parameters
    ----------
    electrical : ElectricalNetwork
        The assembled network.
    """

    def __init__(self, electrical: "ElectricalNetwork"):
        network = electrical.network
        #: Where it is estimated: the lowest frequency above 0 Hz. The
        #: impedance of the shields rises with the frequency, and fewer
        #: electrodes take part.
        self.frequency = min((freq for freq in network.frequencies if freq > 0), default=0.0)
        self._electrical = electrical
        self._own = np.abs(electrical.grounding_shunts(self.frequency)[0])
        node = {name: number for number, name in enumerate(network.buses)}
        self._node = np.array([node[name] for name in electrical.bus_indices], dtype=np.int64)
        self._root_rho, self._lines = self._soil_along_the_lines(network, node)
        self._mutual: Dict[int, np.ndarray] = {}
        self._coupling = self._coupled_to_each_other(network, electrical)

    def _soil_along_the_lines(self, network: "Network", node: Dict[str, int]) -> Tuple[np.ndarray, csr_matrix]:
        """
        The soil at each electrode, and how far apart the electrodes are along the lines.

        Parameters
        ----------
        network : Network
            The network.
        node : dict of str to int
            The place of each bus.

        Returns
        -------
        tuple of (numpy.ndarray, scipy.sparse.csr_matrix)
            The root of the largest specific earth resistance at every
            electrode, and the shortest way between two electrodes in metres.
        """
        table = np.array([
            (node[branch.from_bus], node[branch.to_bus], branch.length, branch.specific_earth_resistance)
            for branch in network.branches.values() if branch.from_bus in node and branch.to_bus in node
        ]).reshape(-1, 4)
        ends = np.sort(table[:, :2].astype(np.int64), axis=1)
        rho = np.array([bus.specific_earth_resistance for bus in network.buses.values()], dtype=float)
        for end in ends.T:
            np.maximum.at(rho, end, table[:, 3])
        # Of several lines between two buses the shortest: the matrix would add them up.
        order = np.lexsort((table[:, 2], ends[:, 1], ends[:, 0]))
        first = order[np.diff(ends[order], axis=0, prepend=-1).any(axis=1)]
        lines = csr_matrix((1000.0 * table[first, 2], ends[first].T), shape=(len(node), len(node)))
        return np.sqrt(rho[self._node]), lines

    def _coupled_to_each_other(self, network: "Network", electrical: "ElectricalNetwork") -> np.ndarray:
        """
        A number for every electrode of a coupling, 0 where there is none.

        Electrodes of the same number: the network has their influence on
        each other already.

        Parameters
        ----------
        network : Network
            The network.
        electrical : ElectricalNetwork
            The assembled network.

        Returns
        -------
        numpy.ndarray
            One number per electrode.
        """
        coupling_of = np.zeros(self._node.size, dtype=np.int64)
        for number, coupling in enumerate(network.electrode_couplings.values(), start=1):
            rows = [electrical.bus_indices[bus] for bus in coupling.buses if bus in electrical.bus_indices]
            coupling_of[rows] = number
        return coupling_of

    def mutual_resistances(self, rows: np.ndarray) -> np.ndarray:
        """
        The mutual resistances of some electrodes to all.

        Parameters
        ----------
        rows : numpy.ndarray
            Rows of the nodal system.

        Returns
        -------
        numpy.ndarray
            One row per electrode in Ohm, zero for the electrode itself and
            for those whose influence the network already has
            (``network.electrode_couplings``). No electrode raises another to
            more than its own potential, so the smaller of the two earthing
            impedances is the upper limit.
        """
        if len(self._mutual) * self._own.size > _KEPT:
            self._mutual.clear()
        missing = np.array([row for row in rows.tolist() if row not in self._mutual], dtype=np.int64)
        step = max(_AT_ONCE // self._own.size, 1)
        for start in range(0, missing.size, step):
            new = missing[start : start + step]
            ways = dijkstra(self._lines, directed=False, indices=self._node[new])[:, self._node]
            with np.errstate(divide="ignore"):
                mutual = np.outer(self._root_rho[new], self._root_rho) / (2 * math.pi * ways)
            np.minimum(mutual, np.minimum.outer(self._own[new], self._own), out=mutual)
            mutual[np.arange(new.size), new] = 0.0
            mutual[(self._coupling[new, None] == self._coupling) & (self._coupling > 0)] = 0.0
            self._mutual.update(zip(new.tolist(), mutual.astype(np.float32), strict=True))
        return np.array([self._mutual[row] for row in rows.tolist()])

    def neighbours_together(self, rows: np.ndarray) -> np.ndarray:
        """
        An order of electrodes in which neighbours in the network follow each other.

        Fault locations that go into one call of :meth:`changes` then share
        most of the electrodes that carry current.

        Parameters
        ----------
        rows : numpy.ndarray
            Rows of the nodal system.

        Returns
        -------
        numpy.ndarray
            Their places in ``rows``, in the order of a walk along the lines.
        """
        nodes = self._lines.shape[0]
        # One more node with a line to every part of the network, where the walk begins.
        starts = np.unique(connected_components(self._lines, directed=False)[1], return_index=True)[1]
        lines = self._lines.tocoo()
        joined = csr_matrix((
            np.ones(lines.nnz + starts.size),
            (np.append(lines.row, np.full(starts.size, nodes)), np.append(lines.col, starts)),
        ), shape=(nodes + 1, nodes + 1))
        place = np.empty(nodes + 1, dtype=np.int64)
        place[depth_first_order(joined, nodes, directed=False, return_predecessors=False)] = np.arange(nodes + 1)
        return np.argsort(place[self._node[rows]])

    def changes(self, own: np.ndarray, responses: np.ndarray, potentials: np.ndarray) -> np.ndarray:
        """
        Estimate what the influence changes for a fault at each of some buses.

        Parameters
        ----------
        own : numpy.ndarray
            Rows of the fault buses.
        responses : numpy.ndarray
            Potentials of the earthing network alone for one ampere into each
            of them, ``(buses, locations)``.
        potentials : numpy.ndarray
            Potentials for the fault at each of them, ``(buses, locations)``.

        Returns
        -------
        numpy.ndarray
            Relative change of the magnitudes of ``Z_E`` and ``U_E``,
            ``(locations, 2)``: 0.1 for 10 % more, NaN where ``U_E`` is zero.
        """
        shares, currents = (self._electrical.electrode_currents(self.frequency, u) for u in (responses, potentials))
        weights = np.abs(shares)
        counting = _counts(weights) | _counts(np.abs(currents))
        leading, beyond = _leading(weights)
        others = np.ones(weights.shape)
        np.put_along_axis(others, leading, 0.0, axis=0)
        places = np.arange(own.size)
        change = np.empty((own.size, 2), dtype=complex)
        step = max(_KEPT // (leading.shape[0] * self._own.size), 1)
        for start in range(0, own.size, step):
            part = places[start : start + step]
            rows, where = np.unique(leading[:, part], return_inverse=True)
            mutual, where = self.mutual_resistances(rows), where.reshape(-1, part.size)
            for place, row in zip(part.tolist(), where.T, strict=True):
                first, by = leading[:, place], np.flatnonzero(counting[:, place])
                raised, raised_in_fault = _raised(shares[first, place], currents[first, place], mutual[row][:, by])
                share, current, other = shares[by, place], currents[by, place], others[by, place]
                change[place] = (
                    raised @ (share * (1 + (1 + beyond[place]) * other)),
                    raised @ (current * (1 + beyond[place] * other)) + raised_in_fault @ (share * other),
                )
        with np.errstate(divide="ignore", invalid="ignore"):
            change /= np.stack([responses[own, places], potentials[own, places]], axis=1)
            return np.abs(1 + change) - 1

    def decisive(self, own: int, response: np.ndarray, potentials: np.ndarray) -> np.ndarray:
        """
        The electrodes that explain the change for a fault at one bus, the most important first.

        Parameters
        ----------
        own : int
            Row of the fault bus.
        response, potentials : numpy.ndarray
            One column of those of :meth:`changes`.

        Returns
        -------
        numpy.ndarray
            Rows of the nodal system. The influence of all other electrodes
            changes neither ``Z_E`` nor ``U_E`` by more than :data:`_UNNAMED`.
        """
        shares, currents = self._electrical.electrode_currents(
            self.frequency, np.stack([response, potentials], axis=1)
        ).T
        leading, beyond = _leading(np.abs(shares)[:, None])
        first = leading[:, 0]
        raised, raised_in_fault = _raised(shares[first], currents[first], self.mutual_resistances(first))
        parts = (1 + beyond[0]) * np.maximum(
            2 * np.abs(raised * shares) / abs(response[own]),
            (np.abs(raised * currents) + np.abs(raised_in_fault * shares)) / (abs(potentials[own]) or math.inf),
        )
        order = np.argsort(parts)
        return order[np.cumsum(parts[order]) > _UNNAMED][::-1]


def _leading(weights: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    The electrodes with the largest currents.

    Parameters
    ----------
    weights : numpy.ndarray
        Magnitudes of the electrode currents, ``(buses, locations)``.

    Returns
    -------
    rows : numpy.ndarray
        The :data:`_LEADING` largest of every column, all where there are fewer.
    beyond : numpy.ndarray
        The sum of all other currents relative to that of these. A pair of two
        others is taken to have the mean mutual resistance of the pairs of one
        of them and a leading one, and its share follows from this ratio.
    """
    start = max(weights.shape[0] - _LEADING, 0)
    rows = np.argpartition(weights, start, axis=0)[start:]
    largest = np.take_along_axis(weights, rows, axis=0).sum(axis=0)
    return rows, np.maximum(weights.sum(axis=0) / largest - 1, 0.0)


def _raised(shares: np.ndarray, currents: np.ndarray, mutual: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    What some electrodes raise others to, for one ampere into the fault bus and for the fault.

    ``einsum`` instead of ``@``: the library behind ``@`` spreads even such
    small products over all processor cores, which is slower than one of them
    and a thousand times slower if they are busy.

    Parameters
    ----------
    shares, currents : numpy.ndarray
        Currents of the electrodes that raise the others.
    mutual : numpy.ndarray
        Their mutual resistances with the others, one row for each of them.

    Returns
    -------
    tuple of numpy.ndarray
        The potentials of the others, for ``shares`` and for ``currents``.
    """
    parts = np.array([shares.real, shares.imag, currents.real, currents.imag], dtype=np.float32)
    raised = np.einsum("ki,ij->kj", parts, mutual)
    return raised[0] + 1j * raised[1], raised[2] + 1j * raised[3]


def _counts(magnitudes: np.ndarray) -> np.ndarray:
    """Which of the currents in every column are not negligible against the largest."""
    return (magnitudes >= _NEGLIGIBLE * magnitudes.max(axis=0)) & (magnitudes > 0)


def _change(value: float, limit: str = "", place: str = "") -> str:
    """A relative change in words, rounded to whole per cent."""
    percent = round(100 * abs(value))
    if not percent:
        return "practically the same"
    return f"{limit}about {percent} % {'higher' if value > 0 else 'lower'}{place}"


class ProximityCase(NamedTuple):
    """
    One finding, in the parts that its message is made of.

    Attributes
    ----------
    change : float
        Relative change of ``Z_E``, which decides between a record and a warning.
    electrodes : str
        The fault and the electrodes, the beginning of the message.
    estimate : str
        The estimated changes in words.
    elements : list of tuple of str
        The elements for the diagnostic.
    """

    change: float
    electrodes: str
    estimate: str
    elements: List[Tuple[str, str]]


#: Where the findings of a study go, see :func:`proximity_cases`.
_CASES: "contextvars.ContextVar[Optional[List[ProximityCase]]]" = contextvars.ContextVar(
    "groundinsight_proximity_cases", default=None
)


@contextlib.contextmanager
def proximity_cases() -> Iterator[List[ProximityCase]]:
    """
    Solve the cases of a study without a warning for each of them.

    Internal API: used by the studies and searches that call
    :func:`groundinsight.run_fault` many times. The result of every case
    keeps its own record.

    Yields
    ------
    list of ProximityCase
        What would have been warnings. A study passes them to
        :func:`report_worst_case`. A search drops them: the values it tries on
        its way, such as a thousandth of the resistivity, say nothing about
        the network it was given.
    """
    cases: List[ProximityCase] = []
    token = _CASES.set(cases)
    try:
        yield cases
    finally:
        _CASES.reset(token)


def _report(case: ProximityCase, stacklevel: int, closing: str = "") -> None:
    """Record or warn, depending on the change of ``Z_E``."""
    message = (
        f"{case.electrodes} stand so close together that the current of each raises the potential at the others. The "
        f"network leaves this out; by an estimate, {case.estimate}. Let groundfield calculate these electrodes "
        f"together and enter their coupling (groundinsight.integrations.groundfield.adapt).{closing}"
    )
    study = _CASES.get()
    if abs(case.change) < WARNED_FROM:
        note(ModelAssumptionWarning, message, code="ELECTRODES_CLOSE", elements=case.elements)
    elif study is None:
        emit(ModelAssumptionWarning, message, code="ELECTRODES_CLOSE", elements=case.elements, stacklevel=stacklevel + 1)
    else:
        # Creating the warning records it with the result; raising it is left to the study.
        ModelAssumptionWarning(message, code="ELECTRODES_CLOSE", elements=case.elements)
        study.append(case)


def report_proximity(electrical: "ElectricalNetwork") -> None:
    """
    Say so if the electrodes influence each other noticeably in the active fault.

    Internal API: called by :func:`groundinsight.run_fault`.

    Parameters
    ----------
    electrical : ElectricalNetwork
        The solved network.
    """
    network = electrical.network
    soil = SoilCoupling(electrical)
    response = electrical.earthing_responses.get(soil.frequency)
    if response is None:
        return
    fault = network.faults[network.active_fault]
    own, potentials = electrical.bus_indices[fault.bus], electrical.u_vectors[soil.frequency]
    z, u = soil.changes(np.array([own]), response[:, None], potentials[:, None])[0].tolist()
    if abs(z) < RECORDED_FROM:
        return
    buses = list(electrical.bus_indices)
    names = [buses[row] for row in soil.decisive(own, response, potentials)]
    case = ProximityCase(
        change=z,
        electrodes=f"Fault '{fault.name}': the electrodes at {listed(names)}",
        estimate=f"Z_E is {_change(z)}" + ("" if math.isnan(u) else f" and U_E {_change(u)}"),
        elements=[("fault", fault.name)] + [("bus", name) for name in names],
    )
    _report(case, stacklevel=3)


def report_proximity_at(names: List[str], changes: np.ndarray) -> None:
    """
    Say so once if the electrodes influence each other noticeably at some of many fault locations.

    Internal API: called by :func:`groundinsight.run_fault_sweep`.

    Parameters
    ----------
    names : list of str
        The fault buses.
    changes : numpy.ndarray
        Relative change of ``Z_E`` and ``U_E`` for each, ``(locations, 2)``.
    """
    concerned = np.flatnonzero(np.abs(changes[:, 0]) >= RECORDED_FROM)
    if not concerned.size:
        return
    buses = [names[place] for place in concerned]
    largest = [int(np.argmax(np.nan_to_num(np.abs(values)))) for values in changes[concerned].T]
    z, u = (float(changes[concerned[place], column]) for column, place in enumerate(largest))
    estimate = f"Z_E is {_change(z, 'up to ', f' (at {buses[largest[0]]!r})')}"
    if not math.isnan(u):
        estimate += f" and U_E {_change(u, 'up to ', f' (at {buses[largest[1]]!r})')}"
    electrodes = f"For a fault at {listed(buses)} ({len(buses)} of {len(names)} locations) the electrodes"
    _report(ProximityCase(z, electrodes, estimate, [("bus", name) for name in buses]), stacklevel=4)


def report_worst_case(cases: List[ProximityCase]) -> None:
    """
    Warn once for all cases of a study.

    Internal API: called by :func:`groundinsight.run_outage_study` and
    :func:`groundinsight.run_sweep`.

    Parameters
    ----------
    cases : list of ProximityCase
        What :func:`proximity_cases` has yielded.
    """
    if cases:
        closing = f" Z_E changes by 5 % or more in {len(cases)} case(s) of the study; this is the largest change."
        _report(max(cases, key=lambda case: abs(case.change)), stacklevel=3, closing=closing)

# simulation/_fault_ports.py

r"""
All fault locations of a network from one factorisation per frequency.

:func:`~groundinsight.run_fault` solves the network with the phase conductor
of the fault bus bonded to its earth. For the next fault bus the bond sits
elsewhere, so the matrix is another one and has to be factorised again. This
module leaves the bond out. What remains does not depend on the fault: one
matrix ``A`` of phase conductors, shields and electrodes per frequency
(:meth:`~groundinsight.electrical_network.ElectricalNetwork._compute_phase_currents_auto`
has the model).

**The fault is a port.** At fault bus ``k`` a current ``I`` leaves the phase
node ``p`` and enters the earth node ``e``, and it is as large as it takes to
bring both to one potential:

$$
x = x_0 + I\,A^{-1}(e_e - e_p), \qquad x_p = x_e,
$$

with ``x_0`` the solution of the sources alone. That is the superposition
method of short-circuit programs. Every location costs two solves with the
factorised matrix per frequency, one of them for its earthing impedance; many
of them go through it as the columns of one right-hand side.

**Sources without a phase conductor to the fault** (``SOURCE_WITHOUT_PHASE_PATH``)
feed straight into the earth node of the fault bus in ``run_fault``. Here they
stand on a node of their own, the *outside* node, and the fault joins that one
to the earth node as well: a second port with a current of its own.

**Groups of nodes without an electrode.** Without the fault bond the phase
conductors float unless a voltage source ties them to an earthed station, and
a station without electrode can float as well. Such a group has a potential
only once the fault joins it to the rest. Two facts replace that potential:
shifting a whole group changes no current, and the currents into it add up to
zero. So one node of the group is held at a reference of 1 S while ``A`` is
factorised, and the shift of the group is one more unknown per location, the
sum of its currents one more equation.

What is left per location is a system of a few equations. With a current
source alone it says what is known beforehand: the fault current is the
source current.

A phase component without a source and without a mesh carries no current
whatever the fault does. Its buses are solved with the shields and electrodes
alone, all in one system.
"""

import logging
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

import numpy as np
from scipy.sparse import csc_matrix, csr_matrix, diags
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import splu

from ..electrical_network import ElectricalNetwork, floating_group_message, without_rounding
from ..models.core_models import Network

logger = logging.getLogger(__name__)

__all__ = ["FaultPorts", "PhaseProxies", "PortSolution"]


class PortSolution(NamedTuple):
    """
    The solution of one frequency for some fault locations, one column per location.

    Attributes
    ----------
    potentials : numpy.ndarray
        Potential of every active bus as in ``ResultBus.uepr_freq``,
        ``(buses, locations)``; NaN in the column of a location for which the
        equations have no solution.
    fault_currents : numpy.ndarray
        ``I_F`` per location.
    earthing_impedances : numpy.ndarray
        ``Z_E`` per location, NaN where it is not defined.
    earthing_responses : numpy.ndarray
        Potentials of the earthing network alone for one ampere into the
        location, ``(buses, locations)``; without meaning where ``Z_E`` is
        not defined.
    """

    potentials: np.ndarray
    fault_currents: np.ndarray
    earthing_impedances: np.ndarray
    earthing_responses: np.ndarray


class PhaseProxies(NamedTuple):
    """
    What rests on phase impedances that no branch type declares (``PHASE_PROXY``).

    Attributes
    ----------
    branches : set of str
        The branches concerned.
    voltage_sources : set of str
        The voltage sources whose current follows from them.
    locations : numpy.ndarray
        Boolean mask over the fault locations.
    """

    branches: Set[str]
    voltage_sources: Set[str]
    locations: np.ndarray


class _View(NamedTuple):
    """
    What all systems of one frequency share.

    Attributes
    ----------
    freq : float
        Frequency in Hz.
    groups : numpy.ndarray
        Per bus the group of buses that shields join.
    earthed : numpy.ndarray
        Per bus whether it has an electrode.
    grounded : numpy.ndarray
        Per bus whether its group has one.
    component : numpy.ndarray
        Per bus the group of buses that phase conductors join.
    system : numpy.ndarray
        Per bus the system a fault there is solved with: its phase
        component, or ``-1 - area`` where that one carries nothing.
    earthing : scipy.sparse.linalg.SuperLU
        The earthing network alone, floating groups held at a reference.
    """

    freq: float
    groups: np.ndarray
    earthed: np.ndarray
    grounded: np.ndarray
    component: np.ndarray
    system: np.ndarray
    earthing: object


class _Feeders(NamedTuple):
    """
    The sources that take part in one system at one frequency.

    Attributes
    ----------
    origins : numpy.ndarray
        Bus row of every source with a current, ``-1`` for remote earth.
    prescribed : complex
        Sum of the currents that do not depend on the network.
    loops : list of tuple
        Per voltage source ``(node it feeds, earth node, E/Z_src, 1/Z_src)``.
    magnitude : float
        Sum of the magnitudes of all currents, ``E/Z_src`` for a voltage source.
    """

    origins: np.ndarray
    prescribed: complex
    loops: List[Tuple[int, int, complex, complex]]
    magnitude: float

    def excite(self, buses: np.ndarray) -> np.ndarray:
        """Per fault bus whether a source with a current stands elsewhere."""
        return (self.origins[:, None] != buses).any(axis=0)

    def current(self, x: np.ndarray) -> np.ndarray:
        """The sum of the source currents for every column of node potentials."""
        total = np.full(x.shape[1], self.prescribed)
        for near, earth, norton, admittance in self.loops:
            total += norton - admittance * (x[near] - x[earth])
        return without_rounding(total, self.magnitude)


def _connected(first: np.ndarray, second: np.ndarray, size: int) -> np.ndarray:
    """The connected component of each of ``size`` nodes joined by the edges ``(first, second)``."""
    graph = csr_matrix((np.ones(first.size), (first, second)), shape=(size, size))
    return connected_components(graph, directed=False)[1]


def _factorised(freq: float, matrix, groups: np.ndarray, earthed: np.ndarray) -> Tuple[object, np.ndarray]:
    """
    Factorise a nodal matrix, one node of every group without electrode held at a reference.

    Parameters
    ----------
    freq : float
        Frequency in Hz, for the message.
    matrix : scipy.sparse.spmatrix
        The matrix.
    groups : numpy.ndarray
        Group per node.
    earthed : numpy.ndarray
        Per node whether it has an electrode.

    Returns
    -------
    factor : scipy.sparse.linalg.SuperLU
        The factorisation.
    floating : numpy.ndarray
        The groups without electrode.

    Raises
    ------
    ValueError
        If the matrix is singular all the same.
    """
    numbers, first = np.unique(groups, return_index=True)
    without = ~np.isin(numbers, groups[earthed])
    reference = np.zeros(matrix.shape[0])
    reference[first[without]] = 1.0
    try:
        # The matrix is symmetric: ordered as such it fills in several times
        # less than with the default ordering for unsymmetric ones.
        factor = splu(csc_matrix(matrix + diags(reference)), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.01,
                      options={"SymmetricMode": True})
    except RuntimeError as exc:
        raise ValueError(f"Singular admittance matrix at f={freq} Hz. Original solver error: {exc}") from exc
    return factor, numbers[without]


def _solve_each(matrix: np.ndarray, rhs: np.ndarray) -> np.ndarray:
    """``np.linalg.solve`` for a stack of systems, with NaN for a singular one."""
    try:
        return np.linalg.solve(matrix, rhs)
    except np.linalg.LinAlgError:
        if len(matrix) == 1:
            return np.full_like(rhs, np.nan)
        return np.concatenate([_solve_each(one[None], side[None]) for one, side in zip(matrix, rhs, strict=True)])


class _OpenSystem:
    """
    One phase component and the whole earthing network, the fault left open.

    Parameters
    ----------
    factor : scipy.sparse.linalg.SuperLU
        The factorised system.
    injection : numpy.ndarray
        The currents of the sources into its nodes.
    ports : list of numpy.ndarray
        Per port the node a fault joins to the earth node of its bus, one
        entry per bus.
    members : numpy.ndarray
        ``(nodes, groups)``: 1 for the nodes of a group without electrode.
    feeders : _Feeders
        The sources.
    """

    def __init__(self, factor, injection: np.ndarray, ports: List[np.ndarray], members: np.ndarray,
                 feeders: _Feeders):
        self.factor = factor
        self.ports = ports
        self.members = members
        self.surplus = injection @ members
        self.at_rest = factor.solve(injection)
        self.feeders = feeders

    def solve(self, buses: np.ndarray) -> np.ndarray:
        """
        Node potentials for a fault at each of some buses.

        Parameters
        ----------
        buses : numpy.ndarray
            Rows of the buses.

        Returns
        -------
        numpy.ndarray
            ``(nodes, buses)``, in the physical frame: the fault current
            flows into the earth of the fault bus. NaN in the column of a
            bus whose equations have no solution.
        """
        ends = [port[buses] for port in self.ports]
        answers = [self._unit_current(buses, end) for end in ends]
        columns = np.arange(buses.size)
        ports, size = len(ends), len(ends) + self.members.shape[1]
        matrix = np.zeros((buses.size, size, size), dtype=complex)
        rhs = np.zeros((buses.size, size, 1), dtype=complex)
        for row, end in enumerate(ends):
            # The fault leaves no voltage across the port ...
            rhs[:, row, 0] = self.at_rest[buses] - self.at_rest[end]
            for column, answer in enumerate(answers):
                matrix[:, row, column] = answer[end, columns] - answer[buses, columns]
            matrix[:, row, ports:] = self.members[end] - self.members[buses]
            # ... and the currents into a group without electrode add up to zero.
            matrix[:, ports:, row] = -matrix[:, row, ports:]
        rhs[:, ports:, 0] = -self.surplus
        unknown = _solve_each(matrix, rhs)[:, :, 0]
        x = self.at_rest[:, None] + self.members @ unknown[:, ports:].T
        for column, answer in enumerate(answers):
            x += answer * unknown[:, column]
        return x

    def _unit_current(self, buses: np.ndarray, ends: np.ndarray) -> np.ndarray:
        """The potentials of one ampere from ``ends`` into the earth nodes of ``buses``, one column per pair."""
        columns = np.arange(buses.size)
        rhs = np.zeros((self.at_rest.size, buses.size), dtype=complex)
        rhs[buses, columns] = 1.0
        rhs[ends, columns] = -1.0
        return self.factor.solve(rhs)


class FaultPorts(ElectricalNetwork):
    """
    A network with the fault left open, to solve it for many fault locations.

    Internal API: used by :mod:`groundinsight.simulation.fault_sweep`; not
    exported from ``groundinsight`` and free to change in any release.

    The model is that of :func:`~groundinsight.run_fault` with
    ``phase_current_mode="auto"``: same tables, same 0 Hz stand-in, same
    trenches, same sources. See the module docstring for the method.

    Parameters
    ----------
    network : Network
        The network. Its active fault gives the scalings, the voltage level
        and the supply area; the locations have to be buses of that area
        (:func:`groundinsight.supply.feeding_groups`).

    Raises
    ------
    ValueError
        For an input ``run_fault`` refuses wherever the fault is, as there.
    """

    def __init__(self, network: Network):
        self._sources_at: List[Tuple[str, int]] = []
        self._areas = np.zeros(0, dtype=np.int64)
        self._views: List[_View] = []
        self._systems: Dict[float, Dict[int, Optional[_OpenSystem]]] = {}
        super().__init__(network, auto_phase_currents=True)

    def _initialize(self) -> None:
        """Assemble what does not depend on the fault location."""
        self._resolve_feeding()
        self._assign_bus_indices()
        self._validate_frequency_coverage()
        self._construct_Y_matrices()
        self._sources_at = [(name, self.bus_indices[source.bus]) for name, source in self.sources.items()
                            if source.bus in self.bus_indices]
        # Buses that active branches join, with or without a shield: what a
        # source has to share with a fault to take part in it.
        tables = self._network_tables()
        inside = tables.branch_in_net
        self._areas = _connected(tables.branch_from[inside], tables.branch_to[inside], self.num_buses)
        self._views = [self._view(float(freq)) for freq in self.network.frequencies]

    # -- the parts of one frequency ------------------------------------------

    def _view(self, freq: float) -> _View:
        """
        The parts of one frequency that all its systems share.

        Parameters
        ----------
        freq : float
            Frequency in Hz.

        Returns
        -------
        _View
            See there.
        """
        self._assert_finite_system(freq, self.Y_sparse[freq], np.zeros(self.num_buses))
        earthing = self._earthing_admittance_sparse(freq)
        groups = self.bus_groups(freq, earthing, loops=False)
        earthed = self.earthed_buses(freq)
        start, end = self._closed_phase_conductors(freq)
        component = _connected(start, end, self.num_buses)
        # A tree has one branch less than buses.
        carrying = (np.bincount(component[start], minlength=self.num_buses)
                    >= np.bincount(component, minlength=self.num_buses))
        carrying[component[[row for _, row in self._sources_at]]] = True
        return _View(
            freq, groups, earthed, np.isin(groups, groups[earthed]), component,
            np.where(carrying[component], component, -1 - self._areas),
            _factorised(freq, earthing, groups, earthed)[0],
        )

    def _closed_phase_conductors(self, freq: float) -> Tuple[np.ndarray, np.ndarray]:
        """Bus rows of the two ends of every closed phase conductor at a frequency."""
        tables = self._network_tables()
        closed = self._phase_admittances(tables, tables.column[freq])[0] != 0
        rows = np.flatnonzero(tables.branch_in_net)[closed]
        return tables.branch_from[rows], tables.branch_to[rows]

    # -- which locations have a solution --------------------------------------

    def refusals(self, buses: np.ndarray) -> Dict[int, str]:
        """
        The locations ``run_fault`` refuses because a potential is not defined.

        A group of buses without electrode has a potential only if the fault
        ties it to an earthed one: as the group of the fault bus, or as the
        one of a voltage source that feeds the fault.

        Parameters
        ----------
        buses : numpy.ndarray
            Bus rows of the locations.

        Returns
        -------
        dict of int to str
            Bus row to the message for the first frequency at which that is
            the case.
        """
        refused: Dict[int, str] = {}
        areas = self._areas[buses]
        for view in self._views:
            if not self._has_ground_reference(view.freq):
                message = self._no_ground_reference_message(view.freq, self._classify_bus_grounding(view.freq))
                return {**dict.fromkeys(buses.tolist(), message), **refused}
            if view.grounded.all():
                continue
            for area in np.unique(areas).tolist():
                self._refuse_in_area(view, area, buses[areas == area], refused)
        return refused

    def _refuse_in_area(self, view: _View, area: int, buses: np.ndarray, refused: Dict[int, str]) -> None:
        """
        Add the refused locations of one area at one frequency to ``refused``.

        Parameters
        ----------
        view : _View
            The frequency.
        area : int
            The area.
        buses : numpy.ndarray
            Bus rows of the locations in it.
        refused : dict of int to str
            Extended in place; a bus it holds already is left as it is.
        """
        tied = [row for name, row in self._sources_at if self._areas[row] == area
                and self._source_admittance(self.sources[name], view.freq) is not None]
        reached = np.isin(view.groups, view.groups[tied])
        anchored = bool(np.any(reached & view.grounded))
        loose = np.unique(view.groups[~view.grounded & ~reached])
        own = view.groups[buses]
        elsewhere = loose.size > np.isin(own, loose).astype(int)
        failing = elsewhere | ~(anchored | view.grounded[buses])
        messages: Dict[int, str] = {}
        for bus, group in zip(buses[failing].tolist(), own[failing].tolist(), strict=True):
            if group not in messages:
                messages[group] = self._undefined_message(view, reached | (view.groups == group))
            refused.setdefault(bus, messages[group])

    def _undefined_message(self, view: _View, joined: np.ndarray) -> str:
        """The message of ``run_fault`` for a fault that ties the buses ``joined`` (a boolean mask) together."""
        undefined = ~view.grounded & ~joined
        if not np.any(joined & view.grounded):
            undefined |= joined
        names = list(self.bus_indices)
        return floating_group_message(view.freq, [names[row] for row in np.flatnonzero(undefined)])

    # -- what qualifies a result ----------------------------------------------

    def check_sources(self, buses: np.ndarray) -> Dict[int, str]:
        """
        The locations a source without any value at the network frequencies reaches.

        A source with values at some of them is said (``SOURCE_FREQUENCY_GAP``).

        Parameters
        ----------
        buses : numpy.ndarray
            Bus rows of the locations.

        Returns
        -------
        dict of int to str
            Bus row to the message ``run_fault`` refuses such a source with.
        """
        refused: Dict[int, str] = {}
        areas = self._areas[buses]
        for area in np.unique(areas).tolist():
            reaching = [name for name, row in self._sources_at if self._areas[row] == area]
            try:
                self._check_source_coverage(reaching, "the swept fault locations")
            except ValueError as exc:
                refused.update(dict.fromkeys(buses[areas == area].tolist(), str(exc)))
        return refused

    def without_phase_path(self, buses: np.ndarray) -> Dict[str, np.ndarray]:
        """
        The locations a source reaches through the earthing network only.

        Parameters
        ----------
        buses : numpy.ndarray
            Bus rows of the locations.

        Returns
        -------
        dict of str to numpy.ndarray
            Per source concerned a boolean mask over the locations.
        """
        found: Dict[str, np.ndarray] = {}
        for view in self._views:
            for name, row in self._sources_at:
                if self._source_injection(self.sources[name], view.freq, 1.0) is None:
                    continue
                apart = (self._areas[buses] == self._areas[row]) & (view.component[buses] != view.component[row])
                if apart.any():
                    found[name] = found.get(name, False) | apart
        return found

    def phase_proxies(self, buses: np.ndarray) -> PhaseProxies:
        """
        Where the result rests on a phase impedance that no branch type declares.

        That is so in a mesh, and between a voltage source and the fault
        (:meth:`~groundinsight.electrical_network.ElectricalNetwork._warn_phase_impedance_proxy`).

        Parameters
        ----------
        buses : numpy.ndarray
            Bus rows of the locations.

        Returns
        -------
        PhaseProxies
            See there.
        """
        found = PhaseProxies(set(), set(), np.zeros(buses.size, dtype=bool))
        tables = self._network_tables()
        rows = np.flatnonzero(tables.branch_in_net)
        for view in self._views:
            admittance, proxied, _ = self._phase_admittances(tables, tables.column[view.freq])
            for key in np.unique(view.system[buses]).tolist() if proxied.any() else ():
                component = view.component == key  # no bus for the key of an idle component
                feeding = {name: row for name, row in self._sources_at if component[row]
                           and self._source_admittance(self.sources[name], view.freq) is not None}
                sources = np.array(list(feeding.values()), dtype=np.int64)
                meshed, decisive = self._decisive_branches(admittance, component, sources, buses[component[buses]])
                if not (proxied & decisive).any():
                    continue
                found.branches.update(tables.branch_names[row] for row in rows[proxied & decisive])
                found.voltage_sources.update(feeding)
                # Without a mesh a location is concerned where a proxied
                # branch parts it from a voltage source.
                declared = rows[decisive & ~proxied]
                apart = _connected(tables.branch_from[declared], tables.branch_to[declared], self.num_buses)
                beyond = (apart[sources][:, None] != apart[buses]).any(axis=0)
                found.locations[:] |= component[buses] & (meshed | beyond)
        return found

    # -- the solution ---------------------------------------------------------

    def solve_faults(self, freq: float, buses: np.ndarray) -> PortSolution:
        """
        Solve a fault at each of some buses.

        Parameters
        ----------
        freq : float
            A frequency of the network.
        buses : numpy.ndarray
            Bus rows of the locations, none of them in :meth:`refusals`.

        Returns
        -------
        PortSolution
            One column per location.
        """
        view = self._views[self._network_tables().column[float(freq)]]
        potentials = np.zeros((self.num_buses, buses.size), dtype=complex)
        currents = np.zeros(buses.size, dtype=complex)
        keys = view.system[buses]
        # Only the systems of this call are kept: locations come in the order
        # of the network, so the next ones mostly need the same.
        ready = self._systems.get(view.freq, {})
        self._systems[view.freq] = {}
        for key in np.unique(keys).tolist():
            here = np.flatnonzero(keys == key)
            try:
                system = ready[key] if key in ready else self._open_system(view, key)
            except ValueError:
                potentials[:, here] = np.nan
                continue
            self._systems[view.freq][key] = system
            if system is None:  # no source reaches these buses
                continue
            x = system.solve(buses[here])
            # A source on the fault bus injects nothing into the earthing network.
            excited = system.feeders.excite(buses[here])
            potentials[:, here] = np.where(excited, -x[: self.num_buses], 0.0)
            currents[here] = system.feeders.current(x)
        return PortSolution(potentials, currents, *self._driving_points(view, buses))

    def _driving_points(self, view: _View, buses: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """
        ``Z_E`` at some buses: the earthing network alone, seen from each of them.

        Parameters
        ----------
        view : _View
            The frequency.
        buses : numpy.ndarray
            Bus rows.

        Returns
        -------
        impedances : numpy.ndarray
            One impedance per bus, NaN for a bus whose group has no electrode.
        responses : numpy.ndarray
            The potentials of all buses that belong to it, one column per bus.
        """
        columns = np.arange(buses.size)
        unit = np.zeros((self.num_buses, buses.size), dtype=complex)
        unit[buses, columns] = 1.0
        responses = view.earthing.solve(unit)
        impedance = responses[buses, columns]
        defined = view.grounded[buses] & np.isfinite(impedance)
        return np.where(defined, impedance, complex(np.nan, np.nan)), responses

    def _open_system(self, view: _View, key: int) -> Optional[_OpenSystem]:
        """
        Assemble and factorise one system of :attr:`_View.system`.

        Parameters
        ----------
        view : _View
            The frequency.
        key : int
            The number of the system.

        Returns
        -------
        _OpenSystem or None
            ``None`` where no source stands in the area.
        """
        component = view.component == key  # no bus for the key of an idle component
        area = self._areas[component][0] if component.any() else -1 - key
        feeding = [(name, row) for name, row in self._sources_at if self._areas[row] == area]
        if not feeding:
            return None
        system = self._coupled_stamps(view.freq, component)
        # The node of the sources that no phase conductor joins to the
        # component; without such a source it does not exist.
        outside = system.size
        rows = np.array([row for _, row in feeding])
        near = np.where(component[rows], system.node[rows], outside)
        size = outside + int(np.any(near == outside))
        injection = np.zeros(outside + 1, dtype=complex)
        loops = self._coupled_sources(
            view.freq, {name for name, _ in feeding}, system.stamps, injection, system.node, component, outside
        )
        groups = self._node_groups(view, system.node, near, feeding, size)
        earthed = np.concatenate([view.earthed, np.zeros(size - self.num_buses, dtype=bool)])
        matrix = system.stamps.matrix(size, self.grounding_shunts(view.freq)[1])
        factor, floating = _factorised(view.freq, matrix, groups, earthed)
        ports = [system.node] * bool(component.any()) + [np.full(self.num_buses, outside)] * (size - outside)
        members = (groups[:, None] == floating).astype(float)
        return _OpenSystem(factor, injection[:size], ports, members, self._feeders(view.freq, feeding, loops))

    def _node_groups(
        self, view: _View, node: np.ndarray, near: np.ndarray, feeding: List[Tuple[str, int]], size: int
    ) -> np.ndarray:
        """
        The groups of nodes of an open system that conductors join.

        Shields join earth nodes, phase conductors phase nodes, the impedance
        of a voltage source one to the other.

        Parameters
        ----------
        view : _View
            The frequency.
        node : numpy.ndarray
            Phase node per bus, ``-1`` where the system has none.
        near : numpy.ndarray
            Node each source feeds.
        feeding : list of tuple
            Name and bus row of each source.
        size : int
            Number of nodes.

        Returns
        -------
        numpy.ndarray
            Group per node.
        """
        start, end = self._closed_phase_conductors(view.freq)
        inside = node[start] >= 0
        tied = np.array([self._source_admittance(self.sources[name], view.freq) is not None for name, _ in feeding])
        rows = np.array([row for _, row in feeding])
        _, first, number = np.unique(view.groups, return_index=True, return_inverse=True)
        return _connected(
            np.concatenate([np.arange(self.num_buses), node[start[inside]], near[tied]]),
            np.concatenate([first[number], node[end[inside]], rows[tied]]),
            size,
        )

    def _feeders(self, freq: float, feeding: List[Tuple[str, int]], loops: Dict[str, tuple]) -> _Feeders:
        """
        What the fault currents are summed from.

        Parameters
        ----------
        freq : float
            Frequency in Hz.
        feeding : list of tuple
            Name and bus row of the sources that take part.
        loops : dict of str to tuple
            The voltage sources whose current follows from the network, as
            ``_coupled_sources`` returns them.

        Returns
        -------
        _Feeders
            See there.
        """
        scaling = self.network.faults[self.network.active_fault].scaling_at(freq)
        origins: List[int] = []
        prescribed, magnitude = 0j, 0.0
        for name, row in feeding:
            current = self._source_injection(self.sources[name], freq, scaling)
            if not current:
                continue
            origins.append(row if self._takes_at_bus(name) else -1)
            magnitude += abs(current)
            if name not in loops:
                prescribed += current
        return _Feeders(np.array(origins, dtype=np.int64), prescribed, list(loops.values()), magnitude)

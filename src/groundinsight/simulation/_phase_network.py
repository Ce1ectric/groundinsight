# simulation/_phase_network.py
r"""
Where the phase currents of a fault flow, for the transient solvers.

Internal API: used by :mod:`groundinsight.simulation.transient`; not exported
from ``groundinsight`` and free to change in any release.

**Why it is needed.** The shield of a branch couples to the current of the
phase conductor next to it. A current source prescribes that current as long
as there is one way from the source to the fault. In a mesh the current
divides between the routes, and the current of a voltage source follows from
every impedance in its loop: the source, the phase conductors, and the
earthing system through which it returns.

**What is modelled.** The network of the stationary solver
(``phase_current_mode="auto"``), written with loop currents. The phase
conductors around the fault bus are a connected graph; a spanning tree of it
holds one way from every bus to the fault. The phase currents of the branches
are

$$
i_p = P\, i_\mathrm{source} + T\, i_\mathrm{loop}
$$

with the entries 0 and +1 or -1, counted from ``from_bus`` to ``to_bus``: a
current source sends its current along the tree (``P``), every branch outside
the tree closes a mesh, and every voltage source closes a loop over the tree
and the earthing system (``T``). Kirchhoff's voltage law around the loops
gives one equation per loop current.

**Why loops and not phase nodes.** In a network without a mesh and without a
voltage source there is no loop: the phase currents are prescribed, the
impedance of the phase conductors does not matter and is not asked for. Where
there are loops, their currents are the only additional unknowns, and in the
time domain they are states like the currents of the shields.
"""

from collections import deque
from dataclasses import dataclass
from typing import Collection, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from groundinsight.models.core_models import Network
from groundinsight.supply import carrying_level, phase_adjacency
from groundinsight.trench import trench_groups


@dataclass(frozen=True)
class PhaseNetwork:
    """
    The ways of the phase currents of one fault.

    Attributes
    ----------
    branches : tuple of str
        Every branch of the network, in the order of the rows below.
    prescribed : numpy.ndarray
        ``P``: a row per branch, a column per entry of :attr:`current_sources`.
    loops : numpy.ndarray
        ``T``: a row per branch, a column per loop.
    current_sources : tuple of str
        The current sources that feed the fault.
    loop_sources : tuple of (str or None)
        The voltage source of every loop, ``None`` for a mesh.
    members : tuple of str
        The branches whose phase conductors form the network around the
        fault, in network order.
    meshed : bool
        Whether they form a mesh.
    without_way : tuple of str
        Sources that no phase conductor joins to the fault.
    """

    branches: Tuple[str, ...]
    prescribed: np.ndarray
    loops: np.ndarray
    current_sources: Tuple[str, ...]
    loop_sources: Tuple[Optional[str], ...]
    members: Tuple[str, ...]
    meshed: bool
    without_way: Tuple[str, ...]

    @property
    def looped(self) -> List[str]:
        """The branches in the loops: their phase impedances decide the currents there."""
        return [name for name, used in zip(self.branches, self.loops.any(axis=1), strict=True) if used]


class _Tree:
    """
    The spanning tree of the phase conductors around a fault bus.

    Parameters
    ----------
    network : Network
        The network.
    fault_bus : str
        Root of the tree.
    level : float or None
        Voltage level of the fault; branches of another one carry nothing.
    opened : collection of str
        Branches whose phase conductor is open besides.

    Attributes
    ----------
    members : list of str
        The branches whose phase conductors are connected to the fault bus,
        in network order.
    chords : list of str
        Those of them outside the tree; each one closes a mesh.
    """

    def __init__(self, network: Network, fault_bus: str, level: Optional[float], opened: Collection[str]):
        self._branches = network.branches
        self._row = {name: row for row, name in enumerate(network.branches)}
        adjacency = phase_adjacency(network, level)
        # Per bus the branch towards the fault and the bus at its other end.
        self._next: Dict[str, Optional[Tuple[str, str]]] = {fault_bus: None}
        queue, connected, on_tree = deque([fault_bus]), set(), set()
        while queue:
            here = queue.popleft()
            for other, name in adjacency.get(here, ()):
                if name in opened:
                    continue
                connected.add(name)
                if other not in self._next:
                    self._next[other] = (name, here)
                    on_tree.add(name)
                    queue.append(other)
        self.members = [name for name in network.branches if name in connected]
        self.chords = [name for name in self.members if name not in on_tree]

    def __contains__(self, bus: str) -> bool:
        return bus in self._next

    def way(self, bus: str) -> np.ndarray:
        """
        The way of a current from a bus to the fault.

        Parameters
        ----------
        bus : str
            A bus of the tree; any other gives no way at all.

        Returns
        -------
        numpy.ndarray
            Per branch of the network +1 where the way runs from its
            ``from_bus`` to its ``to_bus``, -1 where it runs back, else 0.
        """
        way = np.zeros(len(self._row))
        while (step := self._next.get(bus)) is not None:
            name, following = step
            way[self._row[name]] = 1.0 if self._branches[name].from_bus == bus else -1.0
            bus = following
        return way

    def mesh(self, name: str) -> np.ndarray:
        """
        The loop a branch outside the tree closes.

        Parameters
        ----------
        name : str
            The branch; the loop runs from its ``from_bus`` to its ``to_bus``.

        Returns
        -------
        numpy.ndarray
            Like :meth:`way`.
        """
        branch = self._branches[name]
        loop = self.way(branch.to_bus) - self.way(branch.from_bus)
        loop[self._row[name]] = 1.0
        return loop


def phase_network(
    network: Network, fault: str, sources: Sequence[str], coupled: Collection[str], opened: Collection[str] = (),
) -> PhaseNetwork:
    """
    Find the ways of the phase currents of a fault.

    Parameters
    ----------
    network : Network
        The network.
    fault : str
        Name of the fault.
    sources : sequence of str
        The sources that feed it.
    coupled : collection of str
        Branches whose phase conductor couples to its shield. How the current
        divides in a mesh matters only if one of them or a branch in a trench
        carries phase current, or if a voltage source feeds the mesh;
        otherwise the meshes are left out.
    opened : collection of str, optional
        Branches whose phase conductor is open at the frequency in question
        although it conducts at others, as behind a series capacitor at 0 Hz.

    Returns
    -------
    PhaseNetwork
        See the class. A voltage source at the fault bus drives no current
        through the network and gets no loop.
    """
    fault_bus = network.faults[fault].bus
    tree = _Tree(network, fault_bus, carrying_level(network, fault), opened)
    current = _of_type(network, sources, "current")
    voltage = [name for name in _of_type(network, sources, "voltage") if network.sources[name].bus != fault_bus]
    ways = [tree.way(network.sources[name].bus) for name in voltage]
    divided = np.any(ways) or not _coupled_or_in_trench(network, coupled).isdisjoint(tree.members)
    meshes = [tree.mesh(name) for name in tree.chords] if divided else []

    return PhaseNetwork(
        branches=tuple(network.branches),
        prescribed=_columns([tree.way(network.sources[name].bus) for name in current], network),
        loops=_columns(ways + meshes, network),
        current_sources=tuple(current),
        loop_sources=tuple(voltage) + (None,) * len(meshes),
        members=tuple(tree.members),
        meshed=bool(tree.chords),
        without_way=tuple(name for name in sources if network.sources[name].bus not in tree),
    )


def _coupled_or_in_trench(network: Network, coupled: Collection[str]) -> Set[str]:
    """The branches whose phase current induces a voltage, in their own shield or in a neighbour."""
    return set(coupled).union(*(group.branches for group in trench_groups(network)))


def _of_type(network: Network, sources: Sequence[str], source_type: str) -> List[str]:
    """Those of some sources that have a ``source_type``."""
    return [name for name in sources if network.sources[name].source_type == source_type]


def _columns(ways: List[np.ndarray], network: Network) -> np.ndarray:
    """The ways as columns of one matrix with a row per branch."""
    return np.array(ways).reshape(len(ways), len(network.branches)).T

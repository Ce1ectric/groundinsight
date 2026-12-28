# _electrodes.py

r"""
Electrodes in the same soil as entries of the nodal matrix.

An electrode on its own is one admittance ``1/Z_i`` on the diagonal of the
nodal matrix. Electrodes with the mutual resistances ``M_ij``
(:mod:`groundinsight.models.electrode_coupling`) lead the currents

$$
I = \left[\operatorname{diag}(Z) + M\right]^{-1} u
$$

into the soil for the potentials ``u`` of their buses. The inverse takes the
place of the admittances ``1/Z_i``: its diagonal stands where they stood, and
every entry beside it ties two buses together. These entries are no branches.
No fault current takes a way through them, and two buses that only the soil
connects are not connected.
"""

import math
from typing import TYPE_CHECKING, List, NamedTuple, Optional, Sequence

import numpy as np

from .models.electrode_coupling import overcoupled, refuse_shared_electrodes, refuse_unknown_buses

if TYPE_CHECKING:
    from .models.core_models import Bus, Network

__all__ = ["CoupledElectrodes", "ElectrodeGroup", "coupling_of", "electrode_groups", "refuse_reactive_electrodes"]


class ElectrodeGroup(NamedTuple):
    """
    Electrodes of one coupling that are in service.

    Attributes
    ----------
    name : str
        Name of the coupling.
    buses : list of str
        Their buses.
    mutual : numpy.ndarray
        What they raise each other to, one row per bus in Ohm, zero on the
        diagonal.
    """

    name: str
    buses: List[str]
    mutual: np.ndarray


def electrode_groups(network: "Network") -> List[ElectrodeGroup]:
    """
    The electrodes of a network that influence each other.

    Internal API: used by :class:`~groundinsight.electrical_network.ElectricalNetwork`,
    by the transient solvers and by :func:`~groundinsight.check_network`.

    Parameters
    ----------
    network : Network
        The network.

    Returns
    -------
    list of ElectrodeGroup
        One group per coupling, for the specific earth resistances the buses
        have now, without the buses out of service.

    Raises
    ------
    ValueError
        If a bus belongs to two couplings or is not in the network.
    """
    couplings = network.electrode_couplings.values()
    refuse_shared_electrodes(couplings)
    refuse_unknown_buses(couplings, network.buses)
    groups = []
    for coupling in couplings:
        buses = [network.buses[name] for name in coupling.buses]
        there = [i for i, bus in enumerate(buses) if bus.active]
        mutual = coupling.mutual_resistances([bus.specific_earth_resistance for bus in buses])
        groups.append(ElectrodeGroup(coupling.name, [coupling.buses[i] for i in there], mutual[np.ix_(there, there)]))
    return groups


def refuse_reactive_electrodes(network: "Network", groups: Sequence[ElectrodeGroup]) -> None:
    """
    Refuse an electrode with an L or C of its own that others influence.

    Internal API: used by both transient solvers.

    The mutual resistances belong to the current that goes into the soil. An
    inductance or a capacitance beside the electrode takes a part of the
    current of the bus, and nothing in the model says how much of that part
    the neighbours feel. At high frequencies nearly all of it takes this way,
    and the electrodes would give off power.

    Parameters
    ----------
    network : Network
        The network.
    groups : sequence of ElectrodeGroup
        Its electrodes that influence each other.

    Raises
    ------
    ValueError
        If there is one.
    """
    among_others = [network.buses[name] for group in groups if len(group.buses) > 1 for name in group.buses]
    reactive = [bus.name for bus in among_others if _has_reactive_part(bus)]
    if reactive:
        raise ValueError(
            f"Over time, electrodes that influence each other through the soil have to be resistances, but bus(es) "
            f"{reactive} have an inductance or a capacitance as well (L_formula, C_formula). Leave these out of the "
            f"bus types, or take the coupling out of the network (network.remove_electrode_coupling)."
        )


def _has_reactive_part(bus: "Bus") -> bool:
    """Whether an inductance or a capacitance stands beside the resistance of an electrode."""
    inductances, capacitances = (bus.L or {}).values(), (bus.C or {}).values()
    return any(0 < value < math.inf for value in inductances) or any(value > 0 for value in capacitances)


def coupling_of(network: "Network", bus: str) -> Optional[str]:
    """
    The coupling through which other electrodes act on that of a bus.

    Internal API: used by the analyses that treat the electrode of one bus
    as an element of its own.

    Parameters
    ----------
    network : Network
        The network.
    bus : str
        A bus.

    Returns
    -------
    str or None
        Name of the coupling, ``None`` if no other bus of one is in service.
    """
    return next((group.name for group in electrode_groups(network) if bus in group.buses and len(group.buses) > 1), None)


class CoupledElectrodes(NamedTuple):
    """
    The entries of the nodal matrix for the electrodes of all groups.

    Attributes
    ----------
    rows : numpy.ndarray
        Bus rows of the electrodes, ``(m,)``.
    own : numpy.ndarray
        Their entries on the diagonal, ``(m, F)``, one column per frequency.
    first, second : numpy.ndarray
        Bus rows of every ordered pair of two electrodes of a group, ``(p,)``.
    mutual : numpy.ndarray
        The entry between the two, ``(p, F)``.
    """

    rows: np.ndarray
    own: np.ndarray
    first: np.ndarray
    second: np.ndarray
    mutual: np.ndarray

    @classmethod
    def of(cls, groups: Sequence[ElectrodeGroup], rows: dict, impedance: np.ndarray, closed: np.ndarray,
           frequencies: Sequence[float]) -> "CoupledElectrodes":
        """
        Calculate the entries.

        Parameters
        ----------
        groups : sequence of ElectrodeGroup
            The groups.
        rows : dict of str to int
            Row of every bus in service.
        impedance : numpy.ndarray
            Earthing impedance of every bus, ``(n, F)``.
        closed : numpy.ndarray
            Where that is an electrode, same shape. Without one a bus takes
            no current and influences nothing.
        frequencies : sequence of float
            The frequencies in Hz, for messages.

        Returns
        -------
        CoupledElectrodes
            Without a row if there are no groups.

        Raises
        ------
        ValueError
            If the impedances of the buses are too small for their coupling.
        """
        width = impedance.shape[1]
        none = np.zeros(0, dtype=np.int64)
        members, own = [none], [np.zeros((0, width), dtype=complex)]
        first, second, mutual = [none], [none], [np.zeros((0, width), dtype=complex)]
        for group in groups:
            at = np.array([rows[name] for name in group.buses], dtype=np.int64)
            if at.size < 2:
                continue
            block = _admittances(group, impedance[at], closed[at], frequencies)
            i, j = np.nonzero(~np.eye(at.size, dtype=bool))
            members.append(at)
            own.append(np.einsum("iif->if", block))
            first.append(at[i])
            second.append(at[j])
            mutual.append(block[i, j])
        return cls(*map(np.concatenate, (members, own, first, second, mutual)))


def _admittances(group: ElectrodeGroup, impedance: np.ndarray, closed: np.ndarray,
                 frequencies: Sequence[float]) -> np.ndarray:
    """
    The inverse of the impedance matrix of one group, ``(m, m, F)``.

    Parameters
    ----------
    group : ElectrodeGroup
        The group.
    impedance, closed : numpy.ndarray
        Earthing impedance of its buses and where it is an electrode, ``(m, F)``.
    frequencies : sequence of float
        The frequencies in Hz.

    Returns
    -------
    numpy.ndarray
        Zero in the rows and columns of a bus without an electrode.

    Raises
    ------
    ValueError
        If the impedances are too small for the mutual resistances.
    """
    size = len(group.buses)
    # An open electrode gets a row of the unit matrix, which the inverse keeps.
    impedance = np.where(closed, impedance, 1.0)
    # The smallest resistances are the hardest case. Only if they fail is
    # every frequency looked at.
    lowest = impedance.real.min(axis=1, initial=np.inf)
    if overcoupled(group.buses, lowest, group.mutual):
        for column, frequency in enumerate(frequencies):
            there = closed[:, column]
            names = [name for name, use in zip(group.buses, there, strict=True) if use]
            problem = names and overcoupled(names, impedance.real[there, column], group.mutual[np.ix_(there, there)])
            if problem:
                raise ValueError(
                    f"Electrode coupling '{group.name}' does not fit the earthing impedances of its buses at "
                    f"{frequency:g} Hz: {problem} Calculate the coupling with the same electrodes and the same "
                    "soil as the network has, or remove it (network.remove_electrode_coupling)."
                )
    both = closed[:, None] & closed[None, :]
    matrix = np.where(both, group.mutual[:, :, None], 0.0).astype(complex)
    places = np.arange(size)
    matrix[places, places] = impedance
    block = np.moveaxis(np.linalg.inv(np.moveaxis(matrix, 2, 0)), 0, 2)
    return np.where(both, block, 0.0)

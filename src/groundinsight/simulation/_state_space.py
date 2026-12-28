# simulation/_state_space.py
r"""
The lumped network of the state-space solver and its equations.

Internal API: used by :mod:`groundinsight.simulation.transient`; not exported
from ``groundinsight`` and free to change in any release.

**The equations.** The unknowns are the bus potentials ``u`` and the currents
``i`` of everything that has an inductance: the inductances of the electrodes,
the shields, and the loops of :mod:`groundinsight.simulation._phase_network`.
With the phase currents ``i_p = P i_source + T i_loop`` as a function of the
loop currents, Kirchhoff's voltage law along the shields and around the loops
and his current law at the buses are

$$
L \dot{i} + L_w \dot{w} + R\, i + R_w w = C_u u + e, \qquad
C \dot{u} + G u + C_u^T i = J w,
$$

``w`` the waveforms of the sources, ``e`` the EMF of the voltage sources. The
symmetric matrices ``L`` and ``R`` hold every shield and phase conductor with
the coupling between them; for a branch with a coupled shield the phase
conductor has the impedance ``Z_pp = Z_red + Z_m^2/Z_s``, where ``Z_red`` is
the declared phase impedance, all taken at one frequency.

**From there to an ordinary differential equation.** ``z = i + L^{-1} L_w w``
removes the derivative of the waveforms. What has no derivative of its own --
a bus without capacitance, a loop without inductance -- is a linear function
of the other unknowns and of ``w`` and is eliminated. A loop is without
inductance if every impedance in it is a resistance; it is found as an
eigenvector of the loop inductances behind the shields.
"""

import math
from dataclasses import dataclass, field, replace
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
from scipy.linalg import block_diag

from groundinsight._electrodes import CoupledElectrodes, electrode_groups, refuse_reactive_electrodes
from groundinsight.models.core_models import Branch, Bus, Network
from groundinsight.simulation._phase_network import PhaseNetwork
from groundinsight.trench import TrenchImpedances, trench_groups

#: Part of its own inductance below which what a shield leaves of a loop is rounding.
_ROUNDING = 1e-9

#: How much a current may grow by itself over the window before the phase
#: impedances are refused.
_GROWTH = 1e-3


class Shield(NamedTuple):
    """The lumped values of a shield with an inductance; ``start`` and ``end`` are bus indices."""

    name: str
    start: int
    end: int
    resistance: float
    inductance: float
    mutual_resistance: float
    mutual_inductance: float


def _lumped(table: Optional[Dict[float, float]], frequency: float) -> Optional[float]:
    """The value of a lumped field at a frequency, ``None`` without one."""
    return float(table[frequency]) if table and frequency in table else None


def _passive(value: Optional[float], element: str, field_name: str, quantity: str) -> float:
    """
    A lumped value, zero where there is none.

    The integration inverts or integrates every one of these values. A
    negative resistance generates energy, a negative inductance or
    capacitance has no physical realisation at all, and skipping such an
    element would turn a sign error in a fitted formula into a lossless
    network instead of a message.

    Parameters
    ----------
    value : float or None
        The value.
    element : str
        How to name the element, e.g. ``"branch 'L12'"``.
    field_name : str
        The model field, e.g. ``"R_self"``.
    quantity : str
        The physical quantity, e.g. ``"resistance"``.

    Returns
    -------
    float
        ``value`` or zero.

    Raises
    ------
    ValueError
        If the value is negative.
    """
    if value is None:
        return 0.0
    if value < 0:
        raise ValueError(
            f"The state-space solver rejects {element}: {field_name} = {value:g} is "
            f"negative. A passive earthing element cannot have a negative "
            f"{quantity}. Up to 0.6.0 such a value was skipped by the "
            f"positivity guards and the element simply vanished from the model, "
            f"which reads as a lossless -- and therefore never decaying -- "
            f"network rather than as the formula error it is. Check the "
            f"*_formula on the type at the lowest rho and the shortest length "
            f"in the model."
        )
    return value


@dataclass
class LumpedNetwork:
    """
    Electrodes and shields with their ``R``, ``L`` and ``C`` at one frequency.

    Attributes
    ----------
    frequency : float
        The frequency the values are read at, in Hz.
    bus_index : dict of str to int
        Matrix index of every active bus.
    conductance : numpy.ndarray
        ``G``: the resistances of the electrodes, with what they do to each
        other through the soil, and the shields without an inductance.
    capacitance : numpy.ndarray
        ``C`` per bus: its own and half of that of every shield that ends
        there.
    electrode_inductance : dict of int to float
        Inductance of an electrode by bus index.
    shields : list of Shield
        The shields with an inductance.
    resistive : dict of str to tuple
        The shields without one: bus indices of the two ends, conductance.
    skipped : list of str
        Branches with a grounding conductor but without ``R_self`` and
        ``L_self``. One with an infinite value is not among them: its shield
        is declared open, and nothing is missing.
    uncoupled : list of str
        Branches of :attr:`resistive` with mutual values or neighbours in a
        trench, whose coupling is not modelled.
    """

    frequency: float
    bus_index: Dict[str, int] = field(default_factory=dict)
    conductance: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))
    capacitance: np.ndarray = field(default_factory=lambda: np.zeros(0))
    electrode_inductance: Dict[int, float] = field(default_factory=dict)
    shields: List[Shield] = field(default_factory=list)
    resistive: Dict[str, Tuple[int, int, float]] = field(default_factory=dict)
    skipped: List[str] = field(default_factory=list)
    uncoupled: List[str] = field(default_factory=list)

    @classmethod
    def read(cls, network: Network, frequency: float) -> "LumpedNetwork":
        """
        Read and check the lumped values of a network.

        Parameters
        ----------
        network : Network
            The network.
        frequency : float
            One of its frequencies.

        Returns
        -------
        LumpedNetwork
            The values of the active buses and of the branches between them.

        Raises
        ------
        ValueError
            If a bus has no positive resistance to earth, a value is
            negative, a capacitance is infinite, or an electrode that others
            influence through the soil is more than a resistance.
        """
        lumped = cls(frequency)
        active = [(name, bus) for name, bus in network.buses.items() if bus.active]
        lumped.conductance = np.zeros((len(active), len(active)))
        lumped.capacitance = np.zeros(len(active))
        for index, (name, bus) in enumerate(active):
            lumped._add_electrode(index, name, bus)
        lumped._couple_electrodes(network)
        lumped._add_shields(network)
        endless = [name for name, index in lumped.bus_index.items() if math.isinf(lumped.capacitance[index])]
        if endless:
            raise ValueError(
                f"The capacitance to earth of bus(es) {endless} is infinite at {frequency:g} Hz (C_formula, or "
                f"C_self_formula of a branch that ends there), which would be a short circuit. 'nan' stands for an "
                f"open conductor; leave the formula out where there is no capacitance."
            )
        return lumped

    def _add_electrode(self, index: int, name: str, bus: Bus) -> None:
        """Take over the resistance, inductance and capacitance of a bus to earth."""
        resistance = _lumped(bus.R, self.frequency)
        if resistance is None or resistance == math.inf:
            raise ValueError(
                f"Bus '{name}' is missing a resistive ground path "
                "(R_formula). The state-space solver requires every "
                "active bus to have a finite R value."
            )
        if resistance <= 0:
            raise ValueError(
                f"Bus '{name}' has non-positive R = {resistance}; the "
                "state-space solver requires R > 0."
            )
        self.bus_index[name] = index
        self.conductance[index, index] += 1.0 / resistance
        inductance = _passive(_lumped(bus.L, self.frequency), f"bus '{name}'", "L", "inductance")
        if 0 < inductance < math.inf:
            self.electrode_inductance[index] = inductance
        self.capacitance[index] += _passive(_lumped(bus.C, self.frequency), f"bus '{name}'", "C", "capacitance")

    def _couple_electrodes(self, network: Network) -> None:
        """Take over what electrodes do to each other through the soil, which they have to be resistances for."""
        groups = electrode_groups(network)
        if not groups:
            return
        refuse_reactive_electrodes(network, groups)
        resistance = 1.0 / np.diag(self.conductance)[:, None]
        soil = CoupledElectrodes.of(groups, self.bus_index, resistance, resistance > 0, [self.frequency])
        self.conductance[soil.rows, soil.rows] = soil.own[:, 0].real
        self.conductance[soil.first, soil.second] = soil.mutual[:, 0].real

    def _add_shields(self, network: Network) -> None:
        """Take over the shields between active buses; a resistive one couples to nothing in its trench either."""
        for name, branch in network.branches.items():
            ends = (self.bus_index.get(branch.from_bus), self.bus_index.get(branch.to_bus))
            if branch.active and branch.type.grounding_conductor and None not in ends:
                self._add_shield(name, branch, *ends)
        in_trench = {name for group in trench_groups(network) for name in group.branches}
        self.uncoupled += [name for name in self.resistive if name in in_trench and name not in self.uncoupled]

    def _add_shield(self, name: str, branch: Branch, start: int, end: int) -> None:
        """Take over a shield: half its capacitance at each end and, unless it is open, its series impedance."""
        f, element = self.frequency, f"branch '{name}'"
        self.capacitance[[start, end]] += 0.5 * _passive(_lumped(branch.C_self, f), element, "C_self", "capacitance")
        resistance = _passive(_lumped(branch.R_self, f), element, "R_self", "resistance")
        inductance = _passive(_lumped(branch.L_self, f), element, "L_self", "inductance")
        if math.isinf(resistance) or math.isinf(inductance):
            return
        mutual = self._coupling(name, branch)
        if inductance:
            self.shields.append(Shield(name, start, end, resistance, inductance, *mutual))
        elif resistance:
            conductance = 1.0 / resistance
            self.resistive[name] = (start, end, conductance)
            self.conductance[[start, end], [start, end]] += conductance
            self.conductance[[start, end], [end, start]] -= conductance
            if any(mutual):
                self.uncoupled.append(name)
        else:
            self.skipped.append(name)

    def _coupling(self, name: str, branch: Branch) -> Tuple[float, float]:
        """``R_mutual`` and ``M_mutual`` of a branch with a closed shield, zero where there is none; not infinite."""
        mutual = tuple(_lumped(table, self.frequency) or 0.0 for table in (branch.R_mutual, branch.M_mutual))
        if any(map(math.isinf, mutual)):
            raise ValueError(
                f"Branch '{name}' has an infinite R_mutual or M_mutual next to a closed shield. 'nan' stands for an "
                f"open conductor; a shield without coupling has the value 0."
            )
        return mutual


def _scale(matrix: np.ndarray) -> np.ndarray:
    """What to divide every row and column by for a diagonal of 1; 1 where an entry of the diagonal is not positive."""
    diagonal = np.diag(matrix)
    return np.sqrt(np.where(diagonal > 0, diagonal, 1.0))


def _semidefinite(matrix: np.ndarray) -> bool:
    """Whether no eigenvalue of a symmetric matrix is negative but for rounding, every row on its own scale."""
    scale = _scale(matrix)
    values = np.linalg.eigvalsh(matrix / np.outer(scale, scale))
    return bool(values[0] >= -10.0 * values.size * np.finfo(float).eps * values[-1])


def _growth(system: np.ndarray, window: float) -> float:
    """
    The fastest growth among the states of ``x' = A x``.

    Rounding shifts an eigenvalue by some 1e-16 of the largest one. Next to a
    station with 0.05 Ohm and 1 pF, 2e13 1/s, a growth of 5 1/s would hide
    in it. In ``(A - s I)^-1`` with ``s = 1/window`` the slow states have the
    large eigenvalues, ``1/(rate - s)``, and the fast ones hide. A growth
    counts as far as it stands out in one of the two.

    Parameters
    ----------
    system : numpy.ndarray
        ``A``.
    window : float
        Length of the study in s.

    Returns
    -------
    float
        The rate in 1/s, less what rounding can make of it; negative where
        every state dies out.
    """
    size, shift = system.shape[0], 1.0 / window
    noise = 10.0 * size * np.finfo(float).eps
    rates = np.linalg.eigvals(system)
    try:
        inverse = np.linalg.eigvals(np.linalg.inv(system - shift * np.eye(size)))
    except np.linalg.LinAlgError:  # a state grows at exactly this rate
        return shift
    inverse = inverse[inverse != 0]
    slow, blur = shift + 1.0 / inverse, noise * np.abs(inverse).max() / np.abs(inverse) ** 2
    return float(max((rates.real - noise * np.abs(rates).max()).max(), (slow.real - blur).max()))


class StateSpaceModel:
    """
    The network of one fault as ``x' = A x + B w``.

    Parameters
    ----------
    network : Network
        The network.
    lumped : LumpedNetwork
        Its electrodes and shields.
    phase : PhaseNetwork
        The ways of the phase currents.
    reduced : dict of str to complex
        ``Z_red`` of the branches in the loops at the frequency of ``lumped``.
    fault_bus : str
        Bus of the fault.
    waveforms : sequence of str
        The sources in the order of the columns of ``w``.

    Raises
    ------
    ValueError
        If nothing in the network has an inductance or a capacitance.
    """

    def __init__(
        self, network: Network, lumped: LumpedNetwork, phase: PhaseNetwork, reduced: Dict[str, complex],
        fault_bus: str, waveforms: Sequence[str],
    ):
        self._network, self._lumped, self._phase = network, lumped, phase
        self._reduced = reduced
        self._fault = lumped.bus_index[fault_bus]
        self._columns = {name: column for column, name in enumerate(waveforms)}
        self._omega = 2.0 * np.pi * lumped.frequency
        self._rows = {name: row for row, name in enumerate(network.branches)}
        self._first_shield = len(lumped.electrode_inductance)
        self._first_loop = self._first_shield + len(lumped.shields)
        self._size = self._first_loop + phase.loops.shape[1]

        inductance, resistance, inductance_w, resistance_w = self._series()
        incidence, injection, emf = self._incidence()
        self._reduce(inductance, resistance, inductance_w, emf - resistance_w, incidence, injection)
        self._impedances = (inductance, resistance)

    # -- assembly -----------------------------------------------------------

    def _series(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """
        The matrices ``L``, ``R``, ``L_w`` and ``R_w`` of the module docstring.

        Returns
        -------
        tuple of numpy.ndarray
            The first two are square with one row per current, the others
            have one column per waveform.
        """
        self._conductor_matrices = conductors = self._conductors()
        shields, loops, phase = self._first_loop - self._first_shield, slice(self._first_loop, None), self._phase
        # Current of every conductor by the unknown currents and by the waveforms.
        by_current = np.zeros((conductors[0].shape[0], self._size))
        by_current[:shields, self._first_shield:self._first_loop] = np.eye(shields)
        by_current[shields:, loops] = phase.loops[self._carrying]
        by_waveform = np.zeros((conductors[0].shape[0], len(self._columns)))
        for column, name in enumerate(phase.current_sources):
            by_waveform[shields:, self._columns[name]] = phase.prescribed[self._carrying, column]

        inductance, resistance = (by_current.T @ matrix @ by_current for matrix in conductors)
        electrodes = np.arange(self._first_shield)
        inductance[electrodes, electrodes] = list(self._lumped.electrode_inductance.values())
        for loop, source in enumerate(phase.loop_sources, start=self._first_loop):
            if source is not None:
                impedance = self._source_impedance(source)
                resistance[loop, loop] += impedance[0]
                inductance[loop, loop] += impedance[1]
        return (inductance, resistance, *(by_current.T @ matrix @ by_waveform for matrix in conductors))

    def _conductors(self) -> Tuple[np.ndarray, np.ndarray]:
        """
        Inductances and resistances of the shields and of the phase conductors that carry a current.

        Returns
        -------
        tuple of numpy.ndarray
            Two symmetric matrices, the shields first.
        """
        shields, phase, omega = self._lumped.shields, self._phase, self._omega
        self._carrying = np.flatnonzero(phase.prescribed.any(axis=1) | phase.loops.any(axis=1))
        names = list(self._network.branches)
        position = np.array([self._rows[s.name] for s in shields] + self._carrying.tolist(), dtype=int)
        trench = self._trench()[np.ix_(position, position)]
        inductance, resistance = trench.imag / omega if omega else 0.0 * trench.real, trench.real.copy()

        by_name = {shield.name: index for index, shield in enumerate(shields)}
        for index, shield in enumerate(shields):
            resistance[index, index], inductance[index, index] = shield.resistance, shield.inductance
        for own, row in enumerate(self._carrying, start=len(shields)):
            index = by_name.get(names[row])
            impedance = self._reduced.get(names[row], 0j)
            r, x_per_omega = impedance.real, impedance.imag / omega if omega else 0.0
            if index is not None:
                shield = shields[index]
                r_m, l_m = shield.mutual_resistance, shield.mutual_inductance
                resistance[[own, index], [index, own]] += r_m
                inductance[[own, index], [index, own]] += l_m
                behind = self._behind_shield(shield)
                r, x_per_omega = r + behind[0], x_per_omega + behind[1]
            resistance[own, own], inductance[own, own] = r, x_per_omega
        return inductance, resistance

    def _behind_shield(self, shield: Shield) -> Tuple[float, float]:
        """
        Resistance and inductance of ``Z_m^2 / Z_s``, what the shield takes off ``Z_pp``.

        Parameters
        ----------
        shield : Shield
            A shield with an inductance.

        Returns
        -------
        tuple of float
            Its two parts at the frequency of the lumped values; at 0 Hz the
            inductance is its limit ``M^2 / L_s``.
        """
        omega, r_m, l_m = self._omega, shield.mutual_resistance, shield.mutual_inductance
        if omega:
            behind = complex(r_m, omega * l_m) ** 2 / complex(shield.resistance, omega * shield.inductance)
            return behind.real, behind.imag / omega
        return r_m**2 / shield.resistance if shield.resistance else 0.0, l_m**2 / shield.inductance

    def _trench(self) -> np.ndarray:
        """The impedances between the branches that share a trench, a row and a column per branch."""
        matrix = np.zeros((len(self._rows), len(self._rows)), dtype=complex)
        shields = {self._rows[s.name]: complex(s.resistance, self._omega * s.inductance) for s in self._lumped.shields}
        for group in trench_groups(self._network):
            local = replace(group, rows=np.arange(group.rows.size))
            impedance = np.array([[shields.get(row, 1.0)] for row in group.rows])
            usable = np.array([[row in shields] for row in group.rows])
            TrenchImpedances([local], [self._lumped.frequency]).shield_changes(impedance, usable)  # refuses active ones
            matrix[np.ix_(group.rows, group.rows)] = group.mutual_impedance([self._lumped.frequency])[0]
        return matrix

    def _source_impedance(self, name: str) -> Tuple[float, float]:
        """
        Resistance and inductance of a voltage source.

        Parameters
        ----------
        name : str
            The source.

        Returns
        -------
        tuple of float
            ``R`` in Ohm and ``L`` in H.

        Raises
        ------
        ValueError
            If the source has no impedance at the frequency of the lumped
            values, or one that a resistance and an inductance cannot form.
        """
        frequency, omega = self._lumped.frequency, self._omega
        table = self._network.sources[name].source_impedance
        if table is None or frequency not in table:
            raise ValueError(
                f"Voltage source '{name}' has no source_impedance "
                f"defined at f={frequency} Hz."
            )
        resistance, reactance = float(table[frequency].real), float(table[frequency].imag)
        if omega == 0.0 and reactance != 0.0:
            raise ValueError(
                f"Voltage source '{name}' has a reactive source "
                f"impedance (Im(Z_src) = {reactance:g} Ohm) and the "
                f"lumped values are being read at f_eval = 0 Hz, where "
                f"L_src = Im(Z_src) / omega is not defined. Up to 0.6.0 "
                f"this silently produced L_src = 0, i.e. a purely "
                f"resistive source, and the answer then depended on "
                f"nothing but the position of 0 Hz in "
                f"network.frequencies. Pass f_eval=<power frequency> to "
                f"solve(), or give the network an AC frequency to "
                f"parameterise the source loop at."
            )
        if resistance < 0:
            raise ValueError(
                f"Voltage source '{name}' has negative R_src "
                f"({resistance}); cannot synthesise an RLC equivalent."
            )
        if reactance < 0:
            raise ValueError(
                f"Voltage source '{name}' has a capacitive source impedance "
                f"(Im(Z_src) = {reactance:g} Ohm at {frequency:g} Hz). The state-space "
                f"solver takes the source as a resistance in series with an inductance "
                f"L_src = Im(Z_src) / omega, which cannot be negative."
            )
        return resistance, reactance / omega if omega else 0.0

    def _incidence(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        How currents, buses and waveforms are joined.

        Returns
        -------
        incidence : numpy.ndarray
            ``C_u``: the voltage that drives every current, by the potentials.
        injection : numpy.ndarray
            ``J``: the current into every bus, by the waveforms.
        emf : numpy.ndarray
            The EMF in every loop, by the waveforms.
        """
        buses, lumped, sources = len(self._lumped.bus_index), self._lumped, self._network.sources
        incidence = np.zeros((self._size, buses))
        injection, emf = np.zeros((buses, len(self._columns))), np.zeros((self._size, len(self._columns)))
        incidence[np.arange(self._first_shield), list(lumped.electrode_inductance)] = 1.0
        for row, shield in enumerate(lumped.shields, start=self._first_shield):
            incidence[row, shield.end] += 1.0
            incidence[row, shield.start] -= 1.0
        for row, name in enumerate(self._phase.loop_sources, start=self._first_loop):
            if name is not None:
                incidence[row, self._fault] += 1.0
                incidence[row, lumped.bus_index[sources[name].bus]] -= 1.0
                emf[row, self._columns[name]] = 1.0
        for name in self._phase.current_sources:
            injection[lumped.bus_index[sources[name].bus], self._columns[name]] += 1.0
            injection[self._fault, self._columns[name]] -= 1.0
        return incidence, injection, emf

    # -- reduction ----------------------------------------------------------

    def _reduce(
        self, inductance: np.ndarray, resistance: np.ndarray, inductance_w: np.ndarray, drive: np.ndarray,
        incidence: np.ndarray, injection: np.ndarray,
    ) -> None:
        """
        Eliminate what has no derivative; sets ``A``, ``B`` and the way back to currents and potentials.

        Parameters
        ----------
        inductance, resistance : numpy.ndarray
            ``L`` and ``R``.
        inductance_w : numpy.ndarray
            ``L_w``.
        drive : numpy.ndarray
            ``e - R_w`` by the waveforms.
        incidence, injection : numpy.ndarray
            ``C_u`` and ``J``.

        Raises
        ------
        ValueError
            If there is no state.
        """
        basis, own = self._decoupled_loops(inductance)
        resistance, incidence, drive = basis.T @ resistance @ basis, basis.T @ incidence, basis.T @ drive
        moving = np.concatenate([own.any(axis=0), self._lumped.capacitance > 0])
        if not moving.any():
            raise ValueError(
                "State-space solver requires at least one inductive element "
                "(bus L or branch L_self) or one capacitive element. "
                "Otherwise the network has no transient dynamics and the "
                "FFT solver is the right tool."
            )
        currents = moving[: self._size]
        shift = np.zeros(inductance_w.shape)
        shift[currents] = np.linalg.solve(own[np.ix_(currents, currents)], (basis.T @ inductance_w)[currents])

        system = np.block([[-resistance, incidence], [-incidence.T, -self._lumped.conductance]])
        inputs = np.vstack([drive + resistance @ shift, injection + incidence.T @ shift])
        storage = block_diag(own, np.diag(self._lumped.capacitance))[np.ix_(moving, moving)]
        still = ~moving
        # The unknowns without a derivative by the states and the waveforms.
        eliminated = -np.linalg.solve(
            system[np.ix_(still, still)], np.hstack([system[np.ix_(still, moving)], inputs[still]])
        )
        by_state, by_input = np.split(eliminated, [int(moving.sum())], axis=1)
        self.A = np.linalg.solve(storage, system[np.ix_(moving, moving)] + system[np.ix_(moving, still)] @ by_state)
        self.B = np.linalg.solve(storage, inputs[moving] + system[np.ix_(moving, still)] @ by_input)

        self._by_state = np.zeros((moving.size, self.A.shape[0]))
        self._by_state[moving] = np.eye(self.A.shape[0])
        self._by_state[still] = by_state
        self._by_input = np.zeros((moving.size, self.B.shape[1]))
        self._by_input[still] = by_input
        self._by_input[: self._size] -= shift
        for table in (self._by_state, self._by_input):
            table[: self._size] = basis @ table[: self._size]

    def _decoupled_loops(self, inductance: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """
        Choose the loop currents so that no inductance joins them to a shield or to each other.

        Parameters
        ----------
        inductance : numpy.ndarray
            ``L``.

        Returns
        -------
        basis : numpy.ndarray
            The currents by the new ones.
        own : numpy.ndarray
            ``basis^T L basis`` with exact zeros where a loop has no
            inductance.
        """
        loops, others = slice(self._first_loop, None), slice(None, self._first_loop)
        basis = np.eye(self._size)
        own = np.zeros(inductance.shape)
        own[others, others] = inductance[others, others]
        if self._first_loop < self._size:
            follow = np.linalg.solve(inductance[others, others], inductance[others, loops])
            behind = inductance[loops, loops] - inductance[loops, others] @ follow
            # Every loop on its own scale: next to a source with a large
            # reactance the loops of a mesh would look like rounding.
            scale = _scale(inductance[loops, loops])
            values, vectors = np.linalg.eigh(0.5 * (behind + behind.T) / np.outer(scale, scale))
            values[np.abs(values) <= _ROUNDING] = 0.0
            vectors = vectors / scale[:, None]
            basis[loops, loops], basis[others, loops] = vectors, -follow @ vectors
            own[loops, loops] = np.diag(values)
        return basis, own

    def _refuse_growth(self, window: float) -> None:
        """
        Refuse phase impedances that make the network give off energy.

        The impedance matrix of real conductors has a positive semidefinite
        resistance and inductance. ``Z_red`` declared too small -- a
        positive-sequence impedance, which leaves out the earth return and
        the losses in the shield -- can break that. A frequency-domain solve
        returns numbers all the same; here currents could grow without a
        source.

        Parameters
        ----------
        window : float
            Length of the study in s.

        Raises
        ------
        ValueError
            If a state grows within the window; the message names the
            branches.
        """
        if self._first_loop == self._size or all(map(_semidefinite, self._impedances)):
            return
        if _growth(self.A, window) * window <= _GROWTH:
            return
        named = self._too_small() or list(self._reduced)
        raise ValueError(
            f"The state-space solver rejects the phase impedance of {', '.join(map(self._declared, named[:5]))}: with "
            f"it the currents of the network grow without a source. phase_impedance_formula is the impedance of the "
            f"loop phase conductor - earth with the shield bonded at both ends, Z_pp - Z_m**2/Z_s, and has to hold "
            f"the earth return and the losses in the shield. A positive-sequence impedance from a data sheet is "
            f"smaller. Take a type of the library or gi.library.design_cable as a pattern"
            + ("." if any(self._phase.loop_sources) else
               ", or use solver='fft', which solves every frequency on its own.")
        )

    def _declared(self, name: str) -> str:
        """A branch with its phase impedance, and whether that is only the stand-in for a missing one."""
        shown = f"'{name}' ({self._reduced[name]:.3g} Ohm"
        if self._network.branches[name].type.phase_impedance_formula is None:
            shown += ", a stand-in because its type declares no phase_impedance_formula"
        return shown + ")"

    def _too_small(self) -> List[str]:
        """
        The branches whose phase conductor could give off energy, alone or together with one other conductor.

        Returns
        -------
        list of str
            Branches of the loops; the other conductor is the shield of the
            branch or a neighbour in its trench.
        """
        names, shields = list(self._network.branches), len(self._lumped.shields)
        looped = {own: names[row] for own, row in enumerate(self._carrying, start=shields) if names[row] in self._reduced}
        small = set()
        for matrix in self._conductor_matrices:
            others = [other for other in (*range(shields), *looped) if matrix[other, other] > 0]
            products, coupling = np.diag(matrix)[:, None] * matrix[others, others], matrix[:, others]
            outweighed = (products < (1.0 - _ROUNDING) * coupling**2).any(axis=1)
            small |= {name for own, name in looped.items() if outweighed[own]}
        return [name for name in names if name in small]

    # -- results ------------------------------------------------------------

    def outputs(self, buses: Sequence[str], branches: Sequence[str]) -> Tuple[np.ndarray, np.ndarray]:
        """
        Potentials and shield currents by the states and the waveforms.

        Parameters
        ----------
        buses, branches : sequence of str
            Names; an element that is not part of the model gives zeros.

        Returns
        -------
        tuple of numpy.ndarray
            ``C`` and ``D`` of ``y = C x + D w``, the buses first.
        """
        index, shields = self._lumped.bus_index, {s.name: k for k, s in enumerate(self._lumped.shields)}
        select = np.zeros((len(buses) + len(branches), self._by_state.shape[0]))
        for row, name in enumerate(buses):
            if name in index:
                select[row, self._size + index[name]] = 1.0
        for row, name in enumerate(branches, start=len(buses)):
            if name in shields:
                select[row, self._first_shield + shields[name]] = 1.0
            elif name in self._lumped.resistive:
                start, end, conductance = self._lumped.resistive[name]
                select[row, self._size + end] += conductance
                select[row, self._size + start] -= conductance
        return select @ self._by_state, select @ self._by_input

    def run(self, t: np.ndarray, w: np.ndarray, buses: Sequence[str], branches: Sequence[str]) -> np.ndarray:
        """
        Integrate from rest.

        The waveforms are taken as straight between two samples, and the
        integration is exact for such an input.

        Parameters
        ----------
        t : numpy.ndarray
            The samples in s, equally spaced from zero.
        w : numpy.ndarray
            The waveforms, ``(samples, sources)``.
        buses, branches : sequence of str
            As in :meth:`outputs`.

        Returns
        -------
        numpy.ndarray
            ``(samples, buses + branches)``.

        Raises
        ------
        ValueError
            If the declared phase impedances make a current grow by itself.
        """
        from scipy.signal import lsim

        self._refuse_growth(float(t[-1]))
        by_state, by_input = self.outputs(buses, branches)
        states, inputs = self.B.shape
        _, _, x = lsim((self.A, self.B, np.zeros((1, states)), np.zeros((1, inputs))), U=w, T=t)
        return x.reshape(t.size, states) @ by_state.T + w @ by_input.T

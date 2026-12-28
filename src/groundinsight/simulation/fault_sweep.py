# simulation/fault_sweep.py

"""
A fault at every bus of a network, one after another, in one call.

"Which station has the highest earth potential rise, and what is the earthing
impedance at each of them?" takes a fault at every station.
:func:`~groundinsight.run_fault` answers it one location at a time and builds
and factorises the system of equations every time. :func:`run_fault_sweep`
does that once per frequency for all locations
(:mod:`groundinsight.simulation._fault_ports` describes how) and returns the
key figures of :meth:`Network.res_fault
<groundinsight.models.core_models.Network.res_fault>` for every one. The
numbers are those of ``run_fault``; on a medium-voltage network with 2000
stations and three frequencies they take seconds instead of minutes.

No fault has to be defined, and the network is left as it is: nothing is
stored on it, no fault becomes active.

What the call does not return is the state of the whole network for every
location -- the potential of every bus, the current in every shield. That is
what ``run_fault`` is for, at the locations the sweep singles out.
"""

import logging
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

import numpy as np
import polars as pl
from pydantic import BaseModel, Field

from .._proximity import SoilCoupling, report_proximity_at
from ..diagnostics import Diagnostic, InputWarning, ModelAssumptionWarning, collecting, emit, listed, note, unique
from ..electrical_network import FACTOR_ABOVE_ONE
from ..models.characteristic import report_extrapolation
from ..models.core_models import RES_FAULT_SCHEMA, Fault, Network, largest_per_column
from ..network_operations import require_source
from ..progress import StudyHooks
from ..service import overlay_of
from ..supply import feeding_groups
from ..utils.impedance_calculator import render_frequencies
from ._fault_ports import FaultPorts, PortSolution

logger = logging.getLogger(__name__)

__all__ = ["FAULT_SWEEP_SCHEMA", "FaultSweepResult", "run_fault_sweep"]

FAULT_SWEEP_SCHEMA: Dict[str, Any] = {
    name: dtype for name, dtype in RES_FAULT_SCHEMA.items() if name not in ("fault", "n_diagnostics")
}
"""Column layout of :meth:`FaultSweepResult.to_polars`, in output order.

The columns of :data:`~groundinsight.models.core_models.RES_FAULT_SCHEMA`
without the name of the fault and the number of its diagnostics."""

#: The columns that say which row it is.
_KEYS = ("fault_bus", "frequency_Hz", "is_rms")

#: Locations solved together: the columns of one right-hand side. More of them
#: take longer per location, because the arrays leave the processor cache.
_BLOCK = 64


class FaultSweepResult(BaseModel):
    """
    The key figures of a fault at every bus of a sweep.

    Attributes
    ----------
    buses : list of str
        The fault locations of the table, in its order.
    failures : dict of str to str
        Buses for which ``run_fault`` would refuse the fault, mapped to its
        reason. They are absent from the table.
    diagnostics : list of Diagnostic
        What qualifies the results, as ``Result.diagnostics`` for a single
        fault; each condition appears once and names the buses it concerns.

    Examples
    --------
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> sweep = gi.run_fault_sweep(build_minimal())
    >>> print(sweep)
    FaultSweepResult(buses=3, failures=0)
    >>> sweep.to_polars().columns[:6]
    ['fault_bus', 'frequency_Hz', 'is_rms', 'I_F_A', 'I_F_degree', 'EPR_fault_V']
    """

    buses: List[str] = Field(default_factory=list)
    failures: Dict[str, str] = Field(default_factory=dict)
    diagnostics: List[Diagnostic] = Field(default_factory=list)
    _frame: Optional[pl.DataFrame] = None

    def to_polars(self) -> pl.DataFrame:
        """
        The key figures as one table.

        Returns
        -------
        polars.DataFrame
            Per location one row per network frequency and one RMS row
            (``is_rms`` true, ``frequency_Hz`` null), with the columns of
            :meth:`Network.res_fault
            <groundinsight.models.core_models.Network.res_fault>`
            (:data:`FAULT_SWEEP_SCHEMA`).
        """
        return self._frame if self._frame is not None else pl.DataFrame(schema=FAULT_SWEEP_SCHEMA)

    def __str__(self):
        return f"FaultSweepResult(buses={len(self.buses)}, failures={len(self.failures)})"


class _Largest:
    """
    The largest value of one quantity over the buses, for every fault location.

    Parameters
    ----------
    column : str
        Name of the quantity without unit, e.g. ``"EPR_max"``.
    rows : numpy.ndarray
        Rows of the buses that have the quantity, at least one.
    factors : numpy.ndarray
        Per such bus and frequency what the magnitude of its potential is
        multiplied with.
    """

    def __init__(self, column: str, rows: np.ndarray, factors: np.ndarray):
        self.column = column
        self.rows = rows
        self.factors = factors
        self.squares = np.zeros(0)

    def at(self, number: int, magnitudes: np.ndarray, own: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """
        Bus and value per location at one frequency.

        Parameters
        ----------
        number : int
            Number of the frequency; they have to come in order from 0.
        magnitudes : numpy.ndarray
            Magnitude of the potentials, ``(buses, locations)``.
        own : numpy.ndarray
            Row of the fault bus of every location.

        Returns
        -------
        rows : numpy.ndarray
            Row of the bus.
        values : numpy.ndarray
            The value.
        """
        values = magnitudes[self.rows] * self.factors[:, number, None]
        self.squares = values * values + (self.squares if number else 0.0)
        return self._top(values, own)

    def rms(self, own: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """As :meth:`at`, for the RMS over the frequencies since number 0."""
        return self._top(np.sqrt(self.squares), own)

    def _top(self, values: np.ndarray, own: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """Row of the bus and value of the largest entry of every column; the fault bus wins a tie."""
        place = np.searchsorted(self.rows, own)
        place[place == self.rows.size] = 0
        top, value = largest_per_column(values, np.where(self.rows[place] == own, place, -1))
        return self.rows[top], value


class _KeyFigures:
    """
    The table of a sweep while it is filled, one row per location and frequency.

    Parameters
    ----------
    network : Network
        The network.
    size : int
        Number of locations.
    """

    def __init__(self, network: Network, size: int):
        self.frequencies = [float(freq) for freq in network.frequencies]
        self.buses = [name for name, bus in network.buses.items() if bus.active]
        shape = (size, len(self.frequencies) + 1)
        self.columns: Dict[str, np.ndarray] = {
            name: np.full(shape, -1 if dtype == pl.Utf8 else np.nan)
            for name, dtype in FAULT_SWEEP_SCHEMA.items() if name not in _KEYS
        }
        everywhere = np.ones((len(self.buses), len(self.frequencies)))
        self.largest = [_Largest("EPR_max", np.arange(len(self.buses)), everywhere)]
        self._add_factors("U_vT_max", [network.buses[name].k_touch for name in self.buses])
        self._add_factors("U_transfer_max", [network.buses[name].k_transfer for name in self.buses])

    def _add_factors(self, column: str, tables: List[Optional[Dict[float, float]]]) -> None:
        """
        Add a quantity that some buses have as a factor on their EPR.

        Parameters
        ----------
        column : str
            Its name.
        tables : list of dict of float to float, or None
            Per bus the factor per frequency.
        """
        rows = [row for row, table in enumerate(tables) if table is not None]
        if rows:
            factors = np.array([[tables[row][freq] for freq in self.frequencies] for row in rows])
            self.largest.append(_Largest(column, np.array(rows), factors))

    def enter(self, places: np.ndarray, own: np.ndarray, solutions: Iterable[PortSolution]) -> None:
        """
        Fill the rows of some locations.

        Parameters
        ----------
        places : numpy.ndarray
            Their places in the table.
        own : numpy.ndarray
            The rows of their buses.
        solutions : iterable of PortSolution
            Their solution, one frequency after the other.
        """
        for number, solution in enumerate(solutions):
            magnitudes = np.hypot(solution.potentials.real, solution.potentials.imag)
            voltage = solution.potentials[own, np.arange(own.size)]
            fault_current = np.abs(solution.fault_currents)
            earth_current = np.full(own.size, np.nan)
            defined = ~np.isnan(solution.earthing_impedances)
            earth_current[defined] = np.abs(voltage[defined] / solution.earthing_impedances[defined])
            fed = fault_current > 0  # a current of 0 A is a value, the ratio 0/0 is none
            self.columns["r"][places[fed], number] = earth_current[fed] / fault_current[fed]
            self.columns["I_E_A"][places, number] = earth_current
            self.columns["U_E_V"][places, number] = np.abs(voltage)
            self._phasor("I_F", "A", places, number, solution.fault_currents)
            self._phasor("EPR_fault", "V", places, number, voltage)
            self._phasor("Z_E", "Ohm", places, number, solution.earthing_impedances)
            for quantity in self.largest:
                self._extreme(quantity.column, places, number, quantity.at(number, magnitudes, own))
        for quantity in self.largest:
            self._extreme(quantity.column, places, -1, quantity.rms(own))
        for name in ("I_F_A", "EPR_fault_V", "U_E_V", "I_E_A"):
            values = self.columns[name][places, :-1]
            rms = np.sqrt(np.nansum(values * values, axis=1))
            self.columns[name][places, -1] = np.where(np.isnan(values).all(axis=1), np.nan, rms)

    def _phasor(self, name: str, unit: str, places: np.ndarray, number: int, values: np.ndarray) -> None:
        """Enter magnitude and angle of a quantity."""
        self.columns[f"{name}_{unit}"][places, number] = np.abs(values)
        self.columns[f"{name}_degree"][places, number] = np.angle(values, deg=True)

    def _extreme(self, name: str, places: np.ndarray, number: int, top: Tuple[np.ndarray, np.ndarray]) -> None:
        """Enter bus and value of a quantity of :class:`_Largest`."""
        self.columns[f"{name}_bus"][places, number], self.columns[f"{name}_V"][places, number] = top

    def frame(self, locations: List[str], places: np.ndarray) -> pl.DataFrame:
        """
        The table.

        Parameters
        ----------
        locations : list of str
            The fault buses.
        places : numpy.ndarray
            Their places in it.

        Returns
        -------
        polars.DataFrame
            With the schema :data:`FAULT_SWEEP_SCHEMA`.
        """
        width = len(self.frequencies) + 1
        names = np.array([*self.buses, None], dtype=object)  # row -1 is the None
        data: Dict[str, Any] = {
            "fault_bus": [name for name in locations for _ in range(width)],
            "frequency_Hz": [*self.frequencies, None] * len(locations),
            "is_rms": [*[False] * (width - 1), True] * len(locations),
        }
        for name, values in self.columns.items():
            column = values[places].ravel()
            data[name] = names[column].tolist() if FAULT_SWEEP_SCHEMA[name] == pl.Utf8 else column
        return pl.DataFrame({name: data[name] for name in FAULT_SWEEP_SCHEMA}, schema=FAULT_SWEEP_SCHEMA,
                            nan_to_null=True)


class _Sweep:
    """
    A sweep under way: its table, its failures and what qualifies its results.

    Parameters
    ----------
    network : Network
        The network.
    locations : list of str
        The fault buses in the order of the table.
    probe : Fault
        A fault with the scalings and the voltage level of all of them.
    hooks : StudyHooks
        Progress and cancellation; one step is a block of locations.
    strict : bool
        Whether the first location without a solution ends the sweep.
    """

    def __init__(self, network: Network, locations: List[str], probe: Fault, hooks: StudyHooks, strict: bool):
        self.network = network
        self.locations = np.array(locations, dtype=object)
        self.places = {name: place for place, name in enumerate(locations)}
        self.probe = probe
        self.hooks = hooks
        self.strict = strict
        self.figures = _KeyFigures(network, len(locations))
        self.failures: Dict[str, str] = {}
        # Boolean masks over the places, for the messages.
        self.with_neutrals = self._nowhere()
        self.estimated = self._nowhere()
        self.apart: Dict[str, np.ndarray] = {}
        self.proxied_branches: Set[str] = set()
        self.proxied_sources: Set[str] = set()
        #: What the electrodes do to each other, relative change of Z_E and U_E.
        self.influences = np.full((len(locations), 2), np.nan)
        self.soil: Optional[SoilCoupling] = None  # the same electrodes for all groups

    def _nowhere(self) -> np.ndarray:
        """A mask over the places that names none."""
        return np.zeros(len(self.places), dtype=bool)

    def _left(self, names: Iterable[str]) -> List[str]:
        """Those of some locations that are not refused."""
        return [name for name in names if name not in self.failures]

    def refuse(self, reasons: Dict[str, str]) -> None:
        """
        Note locations that have no solution.

        Parameters
        ----------
        reasons : dict of str to str
            Bus to the reason.

        Raises
        ------
        ValueError
            For the first of them if the sweep is a strict one.
        """
        if self.strict and reasons:
            name, reason = next(iter(reasons.items()))
            raise ValueError(f"Fault at bus '{name}': {reason}")
        self.failures.update(reasons)

    def groups(self) -> List[List[str]]:
        """
        Sort the locations by what feeds them and refuse those without a system to solve.

        Returns
        -------
        list of list of str
            The buses that go into one :meth:`solve`.
        """
        inactive = [name for name in self.places if not self.network.buses[name].active]
        self.refuse({name: f"Fault bus '{name}' is inactive or missing; cannot solve." for name in inactive})
        groups, ambiguous = feeding_groups(self.network, self._left(self.places), self.probe.voltage_level)
        self.refuse(ambiguous)
        self.hooks.plan(sum(len(range(0, len(group), _BLOCK)) for group in groups))
        return groups

    def solve(self, group: List[str]) -> None:
        """
        Solve a fault at each bus of a group that the same sources feed.

        Parameters
        ----------
        group : list of str
            One of :meth:`groups`.
        """
        ports = self._open(group)
        if ports is not None:
            rows = np.array([ports.bus_indices[name] for name in group])
            # run_fault looks at the values of the sources first.
            refused = {**ports.refusals(rows), **ports.check_sources(rows)}
            self.refuse({group[place]: refused[row] for place, row in enumerate(rows.tolist()) if row in refused})
            self._qualify(ports, self._left(group))
            self.soil = self.soil or SoilCoupling(ports)
            if len(group) > _BLOCK:
                group = [group[place] for place in self.soil.neighbours_together(rows)]
        for start in range(0, len(group), _BLOCK):
            self.hooks.checkpoint()
            block = group[start : start + _BLOCK]
            self._solve_block(ports, self._left(block))
            self.hooks.advance(block[0] if len(block) == 1 else f"{block[0]} to {block[-1]}")

    def _open(self, group: List[str]) -> Optional[FaultPorts]:
        """
        The network with the fault left open; ``None`` where ``run_fault`` refuses it.

        Parameters
        ----------
        group : list of str
            The buses of the faults.

        Returns
        -------
        FaultPorts or None
            ``None`` after noting all buses of the group as failures.
        """
        overlay = overlay_of(self.network, self.probe.model_copy(update={"bus": group[0]}))
        try:
            return FaultPorts(overlay)
        except ValueError as exc:
            self.refuse(dict.fromkeys(group, str(exc)))
            return None

    def _qualify(self, ports: FaultPorts, names: List[str]) -> None:
        """
        Note what the results at some locations of a group rest on.

        Parameters
        ----------
        ports : FaultPorts
            The solver of the group.
        names : list of str
            The buses of the faults.
        """
        rows = np.array([ports.bus_indices[name] for name in names], dtype=np.int64)
        places = np.array([self.places[name] for name in names], dtype=np.int64)
        self.with_neutrals[places] = ports.feeding.active
        for source, mask in ports.without_phase_path(rows).items():
            self.apart.setdefault(source, self._nowhere())[places[mask]] = True
        proxies = ports.phase_proxies(rows)
        self.proxied_branches |= proxies.branches
        self.proxied_sources |= proxies.voltage_sources
        self.estimated[places[proxies.locations]] = True

    def _solve_block(self, ports: Optional[FaultPorts], names: List[str]) -> None:
        """
        Solve some locations of a group and enter their key figures.

        Parameters
        ----------
        ports : FaultPorts or None
            The solver of the group; ``None`` only where ``names`` is empty.
        names : list of str
            The buses of the faults.
        """
        if ports is None or not names:
            return
        rows = np.array([ports.bus_indices[name] for name in names])
        places = np.array([self.places[name] for name in names])
        self.figures.enter(places, rows, (self._solved(ports, freq, rows, places) for freq in self.figures.frequencies))
        columns = self.figures.columns
        finite = np.isfinite(columns["EPR_max_V"][places, :-1] + columns["I_F_A"][places, :-1])
        self.refuse({
            names[index]: f"Singular admittance matrix at f={self.figures.frequencies[finite[index].argmin()]} Hz: "
                          "the equations have no finite solution."
            for index in np.flatnonzero(~finite.all(axis=1)).tolist()
        })

    def _solved(self, ports: FaultPorts, freq: float, rows: np.ndarray, places: np.ndarray) -> PortSolution:
        """
        Solve one frequency and estimate at one of them what the electrodes do to each other.

        Parameters
        ----------
        ports : FaultPorts
            The solver.
        freq : float
            The frequency.
        rows, places : numpy.ndarray
            Bus rows of the locations and their places in the table.

        Returns
        -------
        PortSolution
            The solution of the locations.
        """
        solution = ports.solve_faults(freq, rows)
        if self.soil is not None and freq == self.soil.frequency:
            earthed = np.flatnonzero(~np.isnan(solution.earthing_impedances))
            self.influences[places[earthed]] = self.soil.changes(
                rows[earthed], solution.earthing_responses[:, earthed], solution.potentials[:, earthed]
            )
        return solution

    def result(self, diagnostics: List[Diagnostic]) -> FaultSweepResult:
        """The result of the sweep, with the diagnostics collected meanwhile."""
        solved = self._left(self.places)
        result = FaultSweepResult(
            buses=solved,
            failures={name: self.failures[name] for name in self.places if name in self.failures},
            diagnostics=diagnostics,
        )
        result._frame = self.figures.frame(solved, np.array([self.places[name] for name in solved]))
        return result

    def report(self) -> None:
        """
        Say once for all locations what qualifies the results.

        Raises
        ------
        ValueError
            If no location has a solution.
        """
        if len(self.failures) == len(self.places):
            reasons = list(dict.fromkeys(self.failures.values()))
            raise ValueError(f"No fault location has a solution. {' '.join(reasons[:3])}")
        self._report_input()
        self._report_phase_side()
        self._report_earth_side()
        solved = self._at(np.ones(len(self.places), dtype=bool))
        report_proximity_at(solved, self.influences[[self.places[name] for name in solved]])

    def _at(self, mask: np.ndarray) -> List[str]:
        """The solved locations of a mask over the places."""
        return self._left(self.locations[mask].tolist())

    def _report_input(self) -> None:
        """``FAULT_LOCATIONS_FAILED`` and ``SCALINGS_INCOMPLETE``."""
        if self.failures:
            failed = list(self.failures)
            emit(
                InputWarning,
                f"{len(failed)} of {len(self.places)} fault locations have no solution and are missing from the "
                f"table: {listed(failed)}. FaultSweepResult.failures has the reason for each, for "
                f"'{failed[0]}': {self.failures[failed[0]]}",
                code="FAULT_LOCATIONS_FAILED",
                elements=[("bus", name) for name in failed],
                stacklevel=4,
            )
        missing = [freq for freq in self.figures.frequencies if freq not in self.probe.scalings]
        if self.probe.scalings and missing:
            emit(
                InputWarning,
                f"'scalings' has no value at {render_frequencies(missing)}; those frequencies are scaled with 1.0 "
                "(full contribution). Add the key with 0.0 to exclude a frequency from the faults, or with 1.0 to "
                "make the choice explicit.",
                code="SCALINGS_INCOMPLETE",
                stacklevel=4,
            )

    def _report_phase_side(self) -> None:
        """``PHASE_PROXY`` and ``SOURCE_WITHOUT_PHASE_PATH``."""
        names = self._at(self.estimated)
        if names:
            branches, sources = sorted(self.proxied_branches), sorted(self.proxied_sources)
            driven = f" and the current of the voltage source(s) {listed(sources)}" if sources else ""
            emit(
                ModelAssumptionWarning,
                f"{len(branches)} branches declare no 'phase_impedance_formula': {listed(branches)}. Their phase "
                "impedance falls back to Z_self for a branch with an intact grounding conductor and to 1 Ohm per km "
                f"(purely real) for one without. The split of the current between parallel routes{driven} rests on "
                f"it, so the results for a fault at {listed(names)} are an estimate. Set "
                "BranchType.phase_impedance_formula to make them physical.",
                code="PHASE_PROXY",
                elements=[("branch", name) for name in branches] + [("source", name) for name in sources]
                + [("bus", name) for name in names],
                stacklevel=4,
            )
        for source, mask in self.apart.items():
            names = self._at(mask)
            if not names:
                continue
            emit(
                ModelAssumptionWarning,
                f"Source '{source}' at bus '{self.network.sources[source].bus}' reaches a fault at {listed(names)} "
                "through the earthing network only: no phase conductor joins the two. Its current is still injected "
                "into the earthing system, as if it returned entirely through soil and shields; the shields then "
                "carry only their galvanic share of it, which is conservative, although physically the source cannot "
                "feed these faults. Check whether "
                "a branch that should carry the phase conductor is inactive or declared open "
                "(phase_impedance_formula 'nan').",
                code="SOURCE_WITHOUT_PHASE_PATH",
                elements=[("source", source)] + [("bus", name) for name in names],
                stacklevel=4,
            )

    def _report_earth_side(self) -> None:
        """``EARTHING_IMPEDANCE_UNDEFINED``, ``FAULT_AT_FEEDING_BUS`` and ``EARTH_CURRENT_EXCEEDS_FAULT_CURRENT``."""
        columns = {name: values[:, :-1] for name, values in self.figures.columns.items()}
        undefined = self._at(np.isnan(columns["Z_E_Ohm"]).any(axis=1))
        if undefined:
            emit(
                ModelAssumptionWarning,
                f"A fault at {listed(undefined)} reaches remote earth only through the loop of a voltage source: "
                "neither the fault bus nor a bus connected to it through shields has an electrode. The earthing "
                "network alone presents an infinite impedance there, so Z_E, the earth current I_E and the reduction "
                "factor r are null.",
                code="EARTHING_IMPEDANCE_UNDEFINED",
                elements=[("bus", name) for name in undefined],
                stacklevel=4,
            )
        feeding = self._at(((columns["I_F_A"] > 0) & (columns["EPR_max_V"] == 0)).any(axis=1))
        if feeding:
            note(
                ModelAssumptionWarning,
                f"{listed(feeding)}: the bus of every source that feeds the fault. The fault current closes through "
                "that station back to the source, nothing is injected into the earthing network, and U_E, I_E and r "
                "are 0; Z_E is still the driving-point impedance of the bus.",
                code="FAULT_AT_FEEDING_BUS",
                elements=[("bus", name) for name in feeding],
            )
        above = self._at((columns["r"] > FACTOR_ABOVE_ONE).any(axis=1) & self.with_neutrals)
        if above:
            note(
                ModelAssumptionWarning,
                f"The earth current of a fault at {listed(above)} exceeds its fault current (r > 1): the currents "
                "that feed the fault cancel in the fault current but return to different buses of the earthing "
                "network. gi.earth_current_contributions lists them for a single fault.",
                code="EARTH_CURRENT_EXCEEDS_FAULT_CURRENT",
                elements=[("bus", name) for name in above],
            )


def _locations(network: Network, buses: Optional[Iterable[str]]) -> List[str]:
    """
    The fault buses of a sweep.

    Parameters
    ----------
    network : Network
        The network.
    buses : iterable of str, optional
        As for :func:`run_fault_sweep`.

    Returns
    -------
    list of str
        Every name once, in the order given.

    Raises
    ------
    ValueError
        If there is none, or if one is not a bus of the network.
    """
    if buses is None:
        names = [name for name, bus in network.buses.items() if bus.active]
    else:
        names = list(dict.fromkeys([buses] if isinstance(buses, str) else buses))
    unknown = [str(name) for name in names if name not in network.buses]
    if unknown:
        raise ValueError(f"Network '{network.name}' has no bus {listed(unknown)}.")
    if not names:
        raise ValueError("A fault sweep needs at least one fault location.")
    return names


def run_fault_sweep(
    network: Network,
    buses: Optional[Iterable[str]] = None,
    *,
    scalings: Optional[Dict[float, float]] = None,
    voltage_level: Optional[float] = None,
    on_error: str = "record",
    progress: Optional[Callable[[int, int, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> FaultSweepResult:
    """
    Solve a fault at every bus and collect the key figures in one table.

    The result is that of one :func:`~groundinsight.run_fault` per bus,
    computed from one factorisation per frequency.

    Parameters
    ----------
    network : Network
        The network. It is not modified; faults defined on it play no part.
    buses : iterable of str, optional
        The fault locations, by default every active bus. The table keeps
        their order; a name given twice counts once.
    scalings : dict of float to float, optional
        ``Fault.scalings`` of all these faults: a factor on every source
        current per frequency. A frequency without a key is scaled with 1.0.
    voltage_level : float, optional
        ``Fault.voltage_level`` of all these faults in kV: the system they
        are in. Needed only for buses that the feeding elements of several
        levels reach.
    on_error : {"record", "raise"}, optional
        ``"record"`` (default) notes a location that ``run_fault`` would
        refuse in ``FaultSweepResult.failures`` and carries on; ``"raise"``
        ends the sweep with that error.
    progress : callable, optional
        ``progress(done, total, label)``, called after every block of up to
        64 locations. See :mod:`groundinsight.progress`.
    should_cancel : callable, optional
        Asked before every block; a true answer raises
        :class:`~groundinsight.progress.StudyCancelled`.

    Returns
    -------
    FaultSweepResult
        The key figures of every location, the locations without a solution
        and the diagnostics.

    Raises
    ------
    ValueError
        If a name in ``buses`` is not a bus of the network, if there is no
        location or no source, if ``on_error`` is not one of the two accepted
        values, if no location at all has a solution, or with
        ``on_error="raise"`` if one of them has none.
    TypeError
        If ``progress`` or ``should_cancel`` is not callable.
    StudyCancelled
        If ``should_cancel()`` returned true.

    Warns
    -----
    InputWarning
        ``FAULT_LOCATIONS_FAILED`` if locations are missing from the table,
        ``SCALINGS_INCOMPLETE`` for an incomplete ``scalings``,
        ``SOURCE_FREQUENCY_GAP`` for a source without a value at some of the
        network frequencies.
    ModelAssumptionWarning
        ``PHASE_PROXY``, ``SOURCE_WITHOUT_PHASE_PATH``,
        ``EARTHING_IMPEDANCE_UNDEFINED``, ``ELECTRODES_CLOSE`` and
        ``CHARACTERISTIC_EXTRAPOLATED`` as for ``run_fault``. Each is raised
        once and names the locations it concerns.

    See Also
    --------
    groundinsight.run_fault : One fault with the state of the whole network.
    groundinsight.run_sweep : One fault over a grid of parameters.

    Examples
    --------
    The station with the highest earth potential rise in a small network:

    >>> import polars as pl
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> table = gi.run_fault_sweep(build_minimal()).to_polars()
    >>> rms = table.filter(pl.col("is_rms")).sort("U_E_V", descending=True)
    >>> [(row["fault_bus"], round(row["U_E_V"], 2)) for row in rms.iter_rows(named=True)]
    [('bus3', 18.03), ('bus2', 7.56), ('bus1', 0.0)]
    """
    if on_error not in ("record", "raise"):
        raise ValueError(f"on_error must be 'record' or 'raise', got {on_error!r}.")
    require_source(network)
    names = _locations(network, buses)
    hooks = StudyHooks("run_fault_sweep", 0, progress, should_cancel)
    probe = Fault(name="fault sweep", bus=names[0], scalings=scalings or {}, voltage_level=voltage_level)
    sweep = _Sweep(network, names, probe, hooks, strict=on_error == "raise")
    with collecting() as sink:
        report_extrapolation(network.buses, network.frequencies)
        for group in sweep.groups():
            sweep.solve(group)
        sweep.report()
    return sweep.result(unique(sink))

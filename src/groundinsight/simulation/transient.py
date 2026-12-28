# simulation/transient.py

"""
Transient Simulation Layer.

This module hosts the high-level :class:`TransientStudy` workflow and the
matching :class:`ResultTransient` Pydantic model. One study object and one
observation contract serve two solvers:

* ``solver="fft"`` samples a user-defined source waveform on a regular time
  grid, transforms it to a frequency spectrum via NumPy's real-valued FFT,
  feeds it into the per-frequency network solve and transforms the result
  back via IFFT.
* ``solver="state_space"`` integrates one linear ODE built from the lumped
  ``R`` / ``L`` / ``C`` fields of the bus and branch types.

Both carry the phase currents along the network of the phase conductors
(:mod:`groundinsight.simulation._phase_network`), so a sinusoid in steady state
gives the phasors of ``gi.run_fault``.

Design choices:

* The FFT solver takes current sources only
  (``Source.source_type='current'``). A current source's
  frequency-dependent ``values`` are *replaced* by the FFT spectrum of the
  user-supplied waveform; the rest of the network remains untouched. A
  Thevenin (voltage) source needs the state-space solver, where the loop
  closure is naturally part of the ODE system.
* Observation points (buses for EPR, branches for shield current) are
  passed *explicitly* to ``set_observation`` -- there is no "all" default,
  to keep memory and post-processing tractable on large networks.
* The phase currents are part of both systems of equations. The current of a
  phase conductor couples to the shield next to it and to the branches of its
  trench; in a mesh it divides by the impedances of the routes, at every
  frequency anew; the current of a voltage source follows from its whole
  loop. Leaving out the coupling, or the phase conductors in the loop of a
  voltage source, puts the peak of the earth potential rise 1.5 to 3.7 times
  too high on cable networks.
* Only sources that feed the fault inject. A source that no active branch
  joins to the fault, or that belongs to another voltage level, contributes
  0 V as in the stationary solver.
"""

import logging
import math
import warnings
from dataclasses import replace
from typing import Callable, Collection, Dict, Iterable, List, Optional, Sequence, Tuple, TYPE_CHECKING

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from groundinsight._electrodes import (
    CoupledElectrodes,
    ElectrodeGroup,
    electrode_groups,
    refuse_reactive_electrodes,
)
from groundinsight._state import restore_on_cancel
from groundinsight.diagnostics import InputWarning, ModelAssumptionWarning, emit
from groundinsight.electrical_network import (
    floating_group_message,
    warn_phase_proxy,
    warn_source_without_phase_path,
)
from groundinsight.models.core_models import ComplexNumber, Network, TransientModelWarning
from groundinsight.progress import StudyHooks
from groundinsight.simulation._coupled_spectrum import Conductors, CoupledSpectrum, SpectralTrench, solve_bins
from groundinsight.simulation._phase_network import PhaseNetwork, phase_network
from groundinsight.simulation._state_space import LumpedNetwork, StateSpaceModel
from groundinsight.supply import carrying_level, feeds_level
from groundinsight.trench import trench_groups
from groundinsight.utils.compat import renamed_parameters

if TYPE_CHECKING:
    import polars as pl  # forward reference for type annotations only
from groundinsight.utils.impedance_calculator import (
    check_passive_impedance,
    check_passive_impedance_array,
    compute_impedance_array,
    dc_substitute_impedance,
    is_short_circuit,
    render_frequencies,
)


logger = logging.getLogger(__name__)


WaveformFunc = Callable[[np.ndarray], np.ndarray]


def _infinite_at(table: Optional[Dict[float, ComplexNumber]], frequency: float) -> bool:
    """Whether a table of impedances has an infinite value at a frequency, the sign of an open conductor."""
    value = (table or {}).get(frequency)
    return value is not None and (math.isinf(value.real) or math.isinf(value.imag))


def _time_grid(t_end: float, dt: float) -> Tuple[np.ndarray, int]:
    """Build the time grid both transient solvers run on.

    Both solvers use this one grid. Two grids derived separately -- say
    ``round(t_end/dt)`` samples rounded *up* to an even count for the FFT and
    ``round(t_end/dt) + 1`` for the state space -- differ in length by one or
    two samples for the same ``(t_end, dt)``: the cheapest cross-check the
    package has, comparing the two results element-wise, would fail on the
    array shape, and the extra state-space sample would sit one ``dt``
    beyond the window the FFT had solved.

    The grid: ``N = round(t_end/dt)``, rounded *up* to an even count, over
    ``t = 0 ... (N-1)*dt``. Two properties are deliberate:

    * ``N*dt >= t_end``: the requested duration is the *period* of the grid,
      never less than asked for. It is the period rather than the last sample
      because the DFT treats the trace as periodic -- a source that repeats
      with ``t_end`` stays exactly periodic in the window, which is what keeps
      a 50 Hz excitation on a bin instead of spreading it over two.
    * ``N`` even, because ``rfft``/``irfft`` round-trip cleanly with the
      default normalisation only then. The adjustment moves the end of the
      window by one ``dt`` and is logged rather than applied silently.

    Parameters
    ----------
    t_end : float
        Length of the simulated window in seconds.
    dt : float
        Sample spacing in seconds.

    Returns
    -------
    tuple of (numpy.ndarray, int)
        The time samples ``0, dt, ..., (N-1)*dt`` and their count ``N``.

    Raises
    ------
    ValueError
        If ``t_end`` or ``dt`` is not strictly positive.
    """
    if t_end <= 0 or dt <= 0:
        raise ValueError("t_end and dt must be strictly positive.")
    n_samples = int(round(t_end / dt))
    if n_samples % 2 == 1:
        n_samples += 1
        logger.debug(
            "Transient time grid extended from %d to %d samples so N is even; "
            "the window is %g s instead of the requested %g s, dt unchanged "
            "at %g s.",
            n_samples - 1,
            n_samples,
            n_samples * dt,
            t_end,
            dt,
        )
    return np.arange(n_samples) * dt, n_samples


def _validated_block_bytes(value) -> Optional[int]:
    """Check the ``fft_block_bytes`` argument of :meth:`TransientStudy.solve`.

    Parameters
    ----------
    value : int or None
        The caller's byte budget for one batch of FFT admittance matrices.

    Returns
    -------
    int or None
        ``value`` as a plain ``int``, or ``None`` for the default.

    Raises
    ------
    TypeError
        If ``value`` is not an integer (``bool`` included, which would
        silently mean a budget of one byte).
    ValueError
        If ``value`` is not positive.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise TypeError(
            f"fft_block_bytes must be a positive integer number of bytes or "
            f"None, got {value!r} ({type(value).__name__})."
        )
    if value <= 0:
        raise ValueError(
            f"fft_block_bytes must be a positive number of bytes, got {value}."
        )
    return int(value)


class ResultTransient(BaseModel):
    """
    Container for the time-domain results of a transient simulation.

    Attributes
    ----------
    time_s : list of float
        Time samples in seconds, equally spaced.
    epr_t : dict of str to list of float
        Mapping of observed bus name to its EPR time series in volts.
    i_branch_t : dict of str to list of float
        Mapping of observed branch name to its branch current time series
        in amperes.
    source_t : dict of str to list of float
        The sampled source waveforms keyed by source name, in the natural
        unit of the source (amperes for current sources, volts for
        voltage sources).
    fault : str
        Name of the fault that was active during the simulation.
    solver : str
        Identifier of the solver that produced this result
        (``"fft"`` or ``"state_space"``).

    Notes
    -----
    The list-typed fields use plain Python lists for JSON
    serialisability. Convert to ``numpy.ndarray`` at the call site if you
    need vectorised post-processing.

    Examples
    --------
    >>> import groundinsight as gi
    >>> net = gi.create_network(name="station", frequencies=[50.0])
    >>> grid = gi.BusType(name="grid", system_type="Substation", voltage_level=20.0,
    ...                   impedance_formula="rho * 0.01")
    >>> line = gi.BranchType(name="line", grounding_conductor=True,
    ...                      self_impedance_formula="0.25 * l",
    ...                      mutual_impedance_formula="0 * l")
    >>> for name in ("B1", "B2"):
    ...     _ = gi.create_bus(name=name, type=grid, network=net)
    >>> _ = gi.create_branch(name="L1", type=line, from_bus="B1", to_bus="B2",
    ...                      length=1.0, network=net)
    >>> _ = gi.create_source(name="S1", bus="B1", values={50.0: 100.0}, network=net)
    >>> _ = gi.create_fault(name="F1", bus="B2", network=net)
    >>> from groundinsight.simulation import waveforms
    >>> study = gi.TransientStudy(net, fault="F1")
    >>> study.set_source_waveform("S1", waveforms.step(100.0, t_on=0.01, t_off=0.03))
    >>> result = study.solve(t_end=0.05, dt=1e-3)
    >>> result.solver, result.fault, len(result.time_s)
    ('fft', 'F1', 50)
    >>> sorted(result.epr_t)
    []
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    time_s: List[float]
    epr_t: Dict[str, List[float]] = Field(default_factory=dict)
    i_branch_t: Dict[str, List[float]] = Field(default_factory=dict)
    source_t: Dict[str, List[float]] = Field(default_factory=dict)
    fault: str
    solver: str = "fft"

    def to_polars(self) -> "pl.DataFrame":  # noqa: F821 -- forward ref
        """
        Convert the result to a Polars DataFrame in long form.

        Returns
        -------
        polars.DataFrame
            A DataFrame with columns ``time_s``, ``signal_kind``
            (``"epr"`` / ``"i_branch"`` / ``"source"``), ``name`` and
            ``value``. Rows are grouped by signal kind and then by name,
            in the insertion order of the result dictionaries, with the
            time axis running inside each group.

        Notes
        -----
        Assembled one *series* at a time -- the time axis and the values as
        NumPy columns, the two label columns as Polars literals -- and
        stacked with ``pl.concat``. A transient of 20 000 samples over
        25 buses and 24 branches is a million rows, and materialising a
        million single-row Python dictionaries to hand them to Polars took
        1.0 s and several hundred MB of temporary objects. Expanding the
        labels inside Polars instead keeps the whole conversion in Arrow:
        the same million-row frame is built in ~0.02 s.
        """
        import polars as pl

        schema = {
            "time_s": pl.Float64,
            "signal_kind": pl.Utf8,
            "name": pl.Utf8,
            "value": pl.Float64,
        }
        time = np.asarray(self.time_s, dtype=float)

        frames: List[pl.DataFrame] = []
        for kind, table in (
            ("epr", self.epr_t),
            ("i_branch", self.i_branch_t),
            ("source", self.source_t),
        ):
            for name, series in table.items():
                frames.append(
                    pl.DataFrame(
                        {
                            "time_s": time,
                            "value": np.asarray(series, dtype=float),
                        }
                    )
                    .with_columns(
                        pl.lit(kind, dtype=pl.Utf8).alias("signal_kind"),
                        pl.lit(name, dtype=pl.Utf8).alias("name"),
                    )
                    .select(list(schema))
                )

        if not frames:
            return pl.DataFrame(schema=schema)
        return pl.concat(frames)

    def statistics(
        self, t_start: Optional[float] = None, t_end: Optional[float] = None
    ) -> "pl.DataFrame":  # noqa: F821 -- forward ref
        """
        Minimum, maximum, peak and RMS of every signal over a time window.

        Parameters
        ----------
        t_start, t_end : float, optional
            The window in s, both ends included; default the whole result.

        Returns
        -------
        polars.DataFrame
            One row per signal (:func:`window_statistics`).

        Raises
        ------
        ValueError
            If the window is empty or ``t_end`` is before ``t_start``.

        Examples
        --------
        >>> import groundinsight as gi
        >>> result = gi.ResultTransient(time_s=[0.0, 0.5, 1.0], epr_t={"B": [0.0, 3.0, -4.0]}, fault="F")
        >>> result.statistics().select("name", "min", "max", "peak_abs").row(0)
        ('B', -4.0, 3.0, 4.0)
        """
        return window_statistics(self.to_polars(), t_start, t_end)


def window_statistics(
    frame: "pl.DataFrame", t_start: Optional[float] = None, t_end: Optional[float] = None  # noqa: F821
) -> "pl.DataFrame":  # noqa: F821
    """
    Statistics of the signals of a long-form transient frame over a window.

    Internal API: also used by :func:`groundinsight.api.views.series_statistics`; not
    exported from ``groundinsight`` and free to change in any release.

    The RMS is the root of the mean square of the samples in the window,
    ``sqrt(mean(x**2))`` -- the RMS over time for the uniform step the
    solvers use; ``peak_abs`` is the largest magnitude, the value an
    insulation or a touch-voltage criterion reads.

    Parameters
    ----------
    frame : polars.DataFrame
        :meth:`ResultTransient.to_polars` (columns ``time_s``,
        ``signal_kind``, ``name``, ``value``).
    t_start, t_end : float, optional
        The window in s, both ends included; default every sample.

    Returns
    -------
    polars.DataFrame
        Columns ``signal_kind``, ``name``, ``t_start_s``, ``t_end_s``,
        ``n_samples``, ``min``, ``max``, ``peak_abs``, ``rms``; one row per
        signal, in the order of the frame.

    Raises
    ------
    ValueError
        If ``t_end`` is before ``t_start`` or the window holds no sample.
    """
    import polars as pl

    if t_start is not None and t_end is not None and t_end < t_start:
        raise ValueError(f"the window ends at {t_end} s, before it starts at {t_start} s")
    window = frame
    if t_start is not None:
        window = window.filter(pl.col("time_s") >= t_start)
    if t_end is not None:
        window = window.filter(pl.col("time_s") <= t_end)
    if window.height == 0:
        raise ValueError(f"no sample between {t_start} s and {t_end} s")
    value = pl.col("value")
    return (
        window.group_by(["signal_kind", "name"], maintain_order=True)
        .agg(
            pl.col("time_s").min().alias("t_start_s"),
            pl.col("time_s").max().alias("t_end_s"),
            pl.len().cast(pl.Int64).alias("n_samples"),
            value.min().alias("min"),
            value.max().alias("max"),
            value.abs().max().alias("peak_abs"),
            (value * value).mean().sqrt().alias("rms"),
        )
    )


class TransientStudy:
    """
    High-level entry point for transient simulations.

    A study binds together a :class:`Network`, the active fault to study,
    a set of source waveforms (one per source contributing to the fault),
    and the list of observation points (buses and branches) that should be
    returned as time series. Calling :meth:`solve` produces a
    :class:`ResultTransient`.

    Parameters
    ----------
    network : Network
        The network model. Buses, branches, sources and faults are taken
        from this object. Nothing is written back -- no impedance, no
        ``active`` flag, no stored result, no ``network.paths`` and not
        ``network.active_fault``.
    fault : str
        Name of the fault this study simulates. It does not have to be the
        network's active fault. It is kept as the attribute ``fault_name``.
        The former keyword ``fault_name`` is accepted as a deprecated alias.

    Examples
    --------
    A 100 A pulse into a resistive two-station network:

    >>> import groundinsight as gi
    >>> net = gi.create_network(name="station", frequencies=[50.0])
    >>> grid = gi.BusType(name="grid", system_type="Substation", voltage_level=20.0,
    ...                   impedance_formula="rho * 0.01")
    >>> line = gi.BranchType(name="line", grounding_conductor=True,
    ...                      self_impedance_formula="0.25 * l",
    ...                      mutual_impedance_formula="0 * l")
    >>> for name in ("B1", "B2"):
    ...     _ = gi.create_bus(name=name, type=grid, network=net)
    >>> _ = gi.create_branch(name="L1", type=line, from_bus="B1", to_bus="B2",
    ...                      length=1.0, network=net)
    >>> _ = gi.create_source(name="S1", bus="B1", values={50.0: 100.0}, network=net)
    >>> _ = gi.create_fault(name="F1", bus="B2", network=net)
    >>> from groundinsight.simulation import waveforms
    >>> study = gi.TransientStudy(net, fault="F1")
    >>> study.set_source_waveform("S1", waveforms.step(100.0, t_on=0.01, t_off=0.03))
    >>> study.set_observation(buses=["B2"], branches=["L1"])
    >>> result = study.solve(t_end=0.05, dt=1e-3)
    >>> round(max(abs(v) for v in result.epr_t["B2"]), 2)
    11.11
    """

    @renamed_parameters(fault_name="fault")
    def __init__(self, network: Network, fault: str):
        if fault not in network.faults:
            raise ValueError(
                f"Fault '{fault}' does not exist in the network."
            )
        self.network = network
        self.fault_name = fault
        self._source_waveforms: Dict[str, WaveformFunc] = {}
        self._obs_buses: List[str] = []
        self._obs_branches: List[str] = []
        # Stand-in impedance for elements that are an ideal short circuit at
        # the 0 Hz bin, and the index of that bin. Both stay ``None`` unless
        # the FFT solver actually meets such an element. See
        # :meth:`_dc_substitute_for` and :meth:`_resolved_z_stack`.
        self._dc_substitute: Optional[float] = None
        self._dc_bin: Optional[int] = None
        # Progress and cancellation of the solve() call in flight; a silent
        # instance outside of one. See :mod:`groundinsight.progress`.
        self._hooks = StudyHooks("TransientStudy.solve", 0)

    def set_source_waveform(self, source_name: str, waveform: WaveformFunc):
        """
        Bind a time-domain waveform to a network source.

        For ``source_type='current'`` the waveform is the injected current
        in amperes. For ``source_type='voltage'`` the waveform is the
        Thevenin EMF in volts (the ``source_impedance`` is taken from the
        :class:`Source` definition). Voltage sources are accepted by the
        state-space solver but rejected by the FFT solver, which still
        only supports current sources — the relevant solver checks the
        type at ``solve()`` time.

        Parameters
        ----------
        source_name : str
            Name of a source defined on the network.
        waveform : callable
            Vectorised function ``f(t) -> values`` mapping a 1-D time
            array to source values of the same shape.

        Raises
        ------
        ValueError
            If the source does not exist on the network.
        """
        src = self.network.sources.get(source_name)
        if src is None:
            raise ValueError(
                f"Source '{source_name}' does not exist in the network."
            )
        if src.source_type not in ("current", "voltage"):
            raise ValueError(
                f"Source '{source_name}' has unknown source_type "
                f"'{src.source_type}'."
            )
        self._source_waveforms[source_name] = waveform

    def set_observation(
        self,
        *,
        buses: Optional[List[str]] = None,
        branches: Optional[List[str]] = None,
    ):
        """
        Declare which buses and branches should be returned as time series.

        Parameters
        ----------
        buses : list of str, optional
            Names of buses whose EPR ``u(t)`` should be returned. Defaults
            to no buses.
        branches : list of str, optional
            Names of branches whose shield current ``i(t)`` should be
            returned. Defaults to no branches.

        Raises
        ------
        ValueError
            If a name is not present in the network.
        """
        for name in buses or []:
            if name not in self.network.buses:
                raise ValueError(f"Bus '{name}' not in network.")
        for name in branches or []:
            if name not in self.network.branches:
                raise ValueError(f"Branch '{name}' not in network.")
        self._obs_buses = list(buses or [])
        self._obs_branches = list(branches or [])

    def solve(
        self,
        *,
        t_end: float,
        dt: float,
        solver: str = "fft",
        f_eval: Optional[float] = None,
        zero_pad: bool = False,
        fft_block_bytes: Optional[int] = None,
        progress: Optional[Callable[[int, int, str], None]] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
    ) -> ResultTransient:
        """
        Run the transient solve and return the resulting time series.

        Parameters
        ----------
        t_end : float
            End time of the simulation in seconds. ``t=0`` is always the
            start. Both solvers use the same grid (see
            :func:`_time_grid`), which may extend by one sample so the
            sample count is even.
        dt : float
            Time-step in seconds. For the FFT solver this determines the
            Nyquist frequency ``f_max = 1/(2*dt)`` and therefore the
            highest harmonic resolved. For the state-space solver ``dt``
            is the integration time-step (first-order hold on the source
            signal between samples).
        solver : {'fft', 'state_space'}, optional
            Solver to use. ``"fft"`` evaluates the ``*_impedance_formula``
            fields of the bus and branch types at every frequency of its
            grid; ``"state_space"`` uses the lumped RLC fields on
            ``BusType`` / ``BranchType``, takes the phase impedance as a
            resistance and an inductance, and integrates with
            :func:`scipy.signal.lsim`. Defaults to ``"fft"``.
        f_eval : float, optional
            *State-space solver only.* The frequency in Hz at which the
            lumped ``R`` / ``L`` / ``C`` values, the phase impedances and the
            Thevenin source impedance are read. The state-space model treats them as
            frequency-independent, so this picks the operating point.
            Must be one of ``network.frequencies``. Defaults to the
            **smallest strictly positive** entry of ``network.frequencies``
            rather than to its first element: with ``[0, 50]`` the first
            element is 0 Hz, where ``L_src = Im(Z_src)/omega`` is not
            defined -- reading it there as zero changes the EPR of the
            reference case by a factor of 680, decided by nothing but the
            order of the frequency list.
        zero_pad : bool, optional
            *FFT solver only.* Solve on a window twice as long and return
            only its first half. The DFT is periodic, so a response that
            has not decayed by ``t_end`` wraps around into the start of
            the trace; doubling the window pushes the wrap out of the
            reported interval. Costs twice the solve time. Defaults to
            ``False``.
        fft_block_bytes : int, optional
            *FFT solver only.* Upper bound in bytes for one batch of
            frequency bins. A bin takes a dense complex admittance matrix,
            ``16 * n**2`` bytes for ``n`` active buses, and where the phase
            conductors form meshes a few columns for every one of their
            loops. The solver assembles and solves at most 512 bins per
            batch; above about 181 buses, or with many loops, this budget
            decides instead, so memory stays bounded for any network size --
            a fixed 512-bin batch would take 1.3 GB at 400 buses and 8.2 GB
            at 1000. The result does not depend on it (every bin is solved on
            its own). A very small budget costs time on mid-size networks,
            because every batch is one pass of the element-wise assembly:
            150 buses and 1001 bins took 4.5 s at 1 MiB (two bins per batch)
            against 0.7 s at the default. A single bin larger than the
            budget is solved on its own and logged. Defaults to 256 MiB.
        progress : callable, optional
            ``progress(done, total, label)``. The FFT solver reports one unit
            per batch of frequency bins solved together (see
            ``fft_block_bytes``), the state-space solver the two stages
            ``"assembled"`` and ``"integrated"``. See
            :mod:`groundinsight.progress`.
        should_cancel : callable, optional
            Asked before the solve and before every unit; a true answer
            raises :class:`~groundinsight.progress.StudyCancelled`. The
            integration of the state-space solver is a single library call
            and cannot be interrupted once it runs.

        Returns
        -------
        ResultTransient
            Time-domain results at the observation points.

        Raises
        ------
        ValueError
            If no source waveform is set, if the time parameters are
            invalid, if ``f_eval`` is not one of ``network.frequencies``,
            if ``fft_block_bytes`` is not positive, if a group of buses has no
            path to earth, if the coupling of a closed shield is infinite, if
            the network is missing the lumped RLC fields required by the
            state-space solver, or if its currents would grow without a
            source because a declared phase impedance is too small.
        TypeError
            If ``fft_block_bytes`` is not an integer, or if ``progress`` or
            ``should_cancel`` is not callable.
        NotImplementedError
            If ``solver`` is not one of the supported identifiers.
        StudyCancelled
            If ``should_cancel()`` returned true; the network is as found.

        Warns
        -----
        TransientModelWarning
            If the active fault carries per-frequency ``scalings`` other
            than 1 (both solvers apply the source waveform as given and
            ignore them), if the FFT window ends while the response is
            still ringing, or if the FFT solver leaves out the constant
            component of the response because buses have no path to earth at
            0 Hz. Code ``TRANSIENT_RESISTIVE_COUPLING_IGNORED``,
            state-space solver only: a shield without an inductance carries
            mutual data.
        ModelAssumptionWarning
            Codes ``PHASE_PROXY`` and ``SOURCE_WITHOUT_PHASE_PATH``, as in
            ``gi.run_fault``: phase currents rest on a phase impedance no
            type declares, or no phase conductor joins a source to the
            fault. Code ``TRANSIENT_WITHOUT_NEUTRALS``: the network has
            neutral-point elements, which take no part in a transient.
        InputWarning
            Code ``TRANSIENT_SOURCE_NOT_CONNECTED``: a source with a waveform
            does not feed the fault, or its source impedance is infinite at
            ``f_eval``. Code ``TRANSIENT_BRANCH_SKIPPED``, state-space solver
            only: a shield has no lumped values.
        DCLimitWarning
            Code ``DC_LIMIT``: an element that is a short circuit at 0 Hz
            is calculated there with a small finite impedance.
        """
        block_bytes = _validated_block_bytes(fft_block_bytes)
        if solver not in ("fft", "state_space"):
            raise NotImplementedError(
                f"Unknown transient solver: '{solver}'. "
                "Supported: 'fft', 'state_space'."
            )
        self._warn_neutrals_left_out()
        self._hooks = StudyHooks(
            "TransientStudy.solve", 0, progress, should_cancel
        )
        try:
            with restore_on_cancel(self.network):
                self._hooks.checkpoint()
                if solver == "fft":
                    return self._solve_fft(
                        t_end=t_end, dt=dt, zero_pad=zero_pad, block_bytes=block_bytes
                    )
                return self._solve_state_space(t_end=t_end, dt=dt, f_eval=f_eval)
        finally:
            self._hooks = StudyHooks("TransientStudy.solve", 0)

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _warn_neutrals_left_out(self) -> None:
        """
        Say that neutral-point elements take no part in a transient.

        The transient solvers apply the waveforms bound to the sources. The
        charging currents of the branches and the current through a neutral
        are derived for the stationary solve only; a study on a network with
        such an element would otherwise leave them out without a word.

        Warns
        -----
        ModelAssumptionWarning
            ``TRANSIENT_WITHOUT_NEUTRALS`` (elements: the active
            neutral-point elements).
        """
        names = [name for name, neutral in self.network.neutrals.items() if neutral.active]
        if names:
            emit(
                ModelAssumptionWarning,
                f"The transient solvers apply the waveforms of the sources only: the neutral-point "
                f"element(s) {', '.join(repr(name) for name in names)} and the charging currents of "
                f"the branches take no part in this study.",
                code="TRANSIENT_WITHOUT_NEUTRALS",
                elements=[("neutral", name) for name in names],
                stacklevel=3,
            )

    def _solve_fft(
        self,
        *,
        t_end: float,
        dt: float,
        zero_pad: bool = False,
        block_bytes: Optional[int] = None,
    ) -> ResultTransient:
        """
        Solve every bin of the spectrum on its own.

        Parameters
        ----------
        t_end, dt : float
            Window and sample spacing in s.
        zero_pad : bool, optional
            Solve on a window twice as long and report its first half.
        block_bytes : int, optional
            Byte budget for one batch of admittance matrices.

        Returns
        -------
        ResultTransient
            The observed potentials and shield currents.

        Raises
        ------
        ValueError
            If there is no waveform, one of them drives a voltage source,
            the window holds fewer than four samples or the fault bus takes
            no part.
        """
        self._require_current_waveforms()
        t_out, n_out = _time_grid(t_end, dt)
        if n_out < 4:
            raise ValueError(
                "t_end / dt yields fewer than four samples; choose a finer dt."
            )
        # ``zero_pad`` doubles the *solved* window and reports only its first
        # half, which moves the periodic wraparound of the DFT out of the
        # interval the user looks at. The waveform is sampled over the whole
        # doubled window rather than zeroed on its second half: a step that is
        # still on at ``t_end`` is still on afterwards, and forcing it to zero
        # would inject a switching edge that is not in the model.
        n_samples = 2 * n_out if zero_pad else n_out
        t = np.arange(n_samples) * dt
        freqs = np.fft.rfftfreq(n_samples, d=dt)

        self._warn_about_fault_scalings()
        signals = self._sampled_waveforms(t)
        spectra = {name: np.fft.rfft(signal) for name, signal in signals.items()}
        bus_index = self._active_bus_index()
        fault_bus = self._active_fault_bus(bus_index)

        # Reuses the impedance-calculator's compile-cache, so each unique
        # type-formula is parsed by SymPy exactly once even though we hit a
        # large number of frequency bins.
        freq_list = freqs.tolist()
        bus_Z = self._eval_bus_impedances(bus_index, freq_list)
        branch_Z = self._eval_branch_self_impedances(bus_index, freq_list)
        floating = self._refuse_floating_buses(bus_index, bus_Z, branch_Z, freqs)
        injecting = self._sources_reaching_fault(list(spectra), fault_bus)
        spectra = {name: spectra[name] for name in injecting}
        mutual_Z = self._eval_mutual_impedances(branch_Z, freq_list)
        phase = self._phase_network(injecting, mutual_Z)
        phase_Z = self._eval_phase_impedances(phase, branch_Z, freq_list)
        networks = self._phase_networks_by_bin(phase, phase_Z, injecting, mutual_Z, freqs)
        networks = self._without_direct_current(networks, spectra, floating)

        # The 0 Hz bin is always part of an FFT grid, and a purely inductive
        # element is an exact short circuit there. That is the physics, not a
        # modelling mistake, but a short has no reciprocal, so those elements
        # get a small finite stand-in for that one bin.
        self._dc_substitute = self._dc_substitute_for(freq_list, bus_Z, branch_Z, phase_Z)
        self._dc_bin = freq_list.index(0.0) if self._dc_substitute is not None else None

        # --- per-frequency solve -------------------------------------------
        # Assembled and solved in blocks of bins: LAPACK is called once per
        # block on a stacked ``(K, n, n)`` array instead of once per bin. K is
        # bounded by the bin cap and by the byte budget (P8): a fixed 512-bin
        # block would grow as 512 * n**2 * 16 B -- 1.3 GB at 400 buses, 8.2 GB
        # at 1000 -- and run out of memory before it ran out of time.
        i_spectrum = self._build_i_stack(
            bus_index, spectra, bus_index[fault_bus], freqs.size
        )
        block = self._planned_block(len(bus_index), block_bytes, phase.loops.shape)
        coupled, i_shields = self._coupled_spectra(
            bus_index, networks, spectra, freqs, branch_Z, mutual_Z, phase_Z
        )
        u_spectrum = self._solve_spectrum(
            bus_index, bus_Z, branch_Z, i_spectrum, freqs, block=block, coupled=coupled
        )

        # --- IFFT for each observation point -------------------------------
        # Over the whole solved window; :meth:`_result` reports its first half
        # where ``zero_pad`` doubled it.
        full = {
            name: np.fft.irfft(u_spectrum[bus_index[name]], n=n_samples)
            for name in self._obs_buses if name in bus_index
        }
        currents = {name: np.fft.irfft(spectrum, n=n_samples) for name, spectrum in i_shields.items()}
        self._check_fft_periodicity(full, zero_pad=zero_pad)
        return self._result(t_out, full, currents, signals, solver="fft")

    def _result(
        self, t: np.ndarray, potentials: Dict[str, np.ndarray], currents: Dict[str, np.ndarray],
        signals: Dict[str, np.ndarray], *, solver: str,
    ) -> ResultTransient:
        """
        Put the solved series into the result object.

        Parameters
        ----------
        t : numpy.ndarray
            The reported samples in s.
        potentials, currents : dict of str to numpy.ndarray
            Series by bus and by branch, at least as long as ``t``. An
            observed element without one, because it is inactive, was at rest.
        signals : dict of str to numpy.ndarray
            The sampled waveforms.
        solver : str
            Identifier of the solver.

        Returns
        -------
        ResultTransient
            The observed series over ``t``.
        """
        rest = np.zeros(t.size)

        def reported(names: Iterable[str], series: Dict[str, np.ndarray]) -> Dict[str, List[float]]:
            return {name: series.get(name, rest)[: t.size].tolist() for name in names}

        return ResultTransient(
            time_s=t.tolist(),
            epr_t=reported(self._obs_buses, potentials),
            i_branch_t=reported(self._obs_branches, currents),
            source_t=reported(signals, signals),
            fault=self.fault_name,
            solver=solver,
        )

    def _require_current_waveforms(self) -> None:
        """Refuse a study of the FFT solver without a waveform or with one of a voltage source."""
        self._require_waveforms()
        for src_name in self._source_waveforms:
            if self.network.sources[src_name].source_type != "current":
                raise ValueError(
                    f"Source '{src_name}' is a voltage source; the FFT "
                    "transient solver only supports current sources. Use "
                    "solver='state_space' for Thevenin sources."
                )

    def _require_waveforms(self) -> None:
        """Refuse a study without a waveform."""
        if not self._source_waveforms:
            raise ValueError(
                "No source waveform set. Call set_source_waveform(...) first."
            )

    def _sampled_waveforms(self, t: np.ndarray) -> Dict[str, np.ndarray]:
        """
        Evaluate every waveform on the time grid.

        Parameters
        ----------
        t : numpy.ndarray
            The samples in s.

        Returns
        -------
        dict of str to numpy.ndarray
            One value per sample and source.

        Raises
        ------
        ValueError
            If a waveform returns another shape.
        """
        signals: Dict[str, np.ndarray] = {}
        for src_name, wave in self._source_waveforms.items():
            sig = np.asarray(wave(t), dtype=float)
            if sig.shape != t.shape:
                raise ValueError(
                    f"Waveform for source '{src_name}' returned shape "
                    f"{sig.shape}, expected {t.shape}."
                )
            signals[src_name] = sig
        return signals

    def _active_bus_index(self) -> Dict[str, int]:
        """The matrix index of every active bus; refuses a network without one."""
        active = [name for name, bus in self.network.buses.items() if bus.active]
        if not active:
            raise ValueError("Network has no active buses.")
        return {name: index for index, name in enumerate(active)}

    def _active_fault_bus(self, bus_index: Dict[str, int]) -> str:
        """The bus of the study's fault; refuses an inactive one."""
        fault_bus = self.network.faults[self.fault_name].bus
        if fault_bus not in bus_index:
            raise ValueError(
                f"Fault bus '{fault_bus}' is inactive or missing; cannot "
                "solve the transient case."
            )
        return fault_bus

    # ------------------------------------------------------------------
    # phase currents (both solvers)
    # ------------------------------------------------------------------

    def _phase_network(
        self, feeding: Sequence[str], coupled: Collection[str], opened: Collection[str] = (), where: str = ""
    ) -> PhaseNetwork:
        """
        The ways of the phase currents, with a word on what they rest on.

        Parameters
        ----------
        feeding : sequence of str
            The sources that feed the fault.
        coupled : collection of str
            Branches whose phase conductor couples to its shield.
        opened : collection of str, optional
            Branches whose phase conductor is open at the frequency the
            values are read at, although it conducts at others.
        where : str, optional
            That frequency for a message, e.g. ``" at 0 Hz"``.

        Returns
        -------
        PhaseNetwork
            See the class.

        Warns
        -----
        ModelAssumptionWarning
            ``SOURCE_WITHOUT_PHASE_PATH`` for a source that no phase
            conductor joins to the fault; ``PHASE_PROXY`` where the current
            of a loop follows from a phase impedance no type declares. Both
            as in ``run_fault``.
        """
        phase = phase_network(self.network, self.fault_name, feeding, coupled, opened)
        fault = self.network.faults[self.fault_name]
        for name in phase.without_way:
            warn_source_without_phase_path(self.network.sources[name], fault, where, stacklevel=5)
        proxied = self._proxied(phase)
        if proxied:
            warn_phase_proxy(
                self.fault_name, proxied, self._broken_shields(proxied),
                [name for name in phase.loop_sources if name is not None], meshed=phase.meshed, stacklevel=5,
            )
        return phase

    def _phase_networks_by_bin(
        self, phase: PhaseNetwork, phase_Z: Dict[str, np.ndarray], feeding: Sequence[str], coupled: Collection[str],
        freqs: np.ndarray,
    ) -> List[Tuple[PhaseNetwork, np.ndarray]]:
        """
        The ways of the phase currents in every bin of the FFT.

        A declared phase impedance can be infinite in some bins only: a
        series capacitor is open at 0 Hz. There the conductor is no way for
        a current, as at such a frequency in ``run_fault``. Outside the loops
        no impedance is asked for, and the one at 0 Hz is evaluated here.

        Parameters
        ----------
        phase : PhaseNetwork
            The ways while every one of these conductors is closed.
        phase_Z : dict of str to numpy.ndarray
            Impedance of the phase conductors in the loops over all bins.
        feeding : sequence of str
            The sources that feed the fault.
        coupled : collection of str
            Branches whose phase conductor couples to its shield.
        freqs : numpy.ndarray
            Frequency of the bins in Hz; the first one is 0 Hz.

        Returns
        -------
        list of tuple of (PhaseNetwork, numpy.ndarray)
            The ways and the bins they hold in.

        Warns
        -----
        ModelAssumptionWarning
            ``SOURCE_WITHOUT_PHASE_PATH`` for a source that loses its way in
            some bins.
        """
        opened: Dict[int, Tuple[str, ...]] = {}
        for name in phase.members:
            impedance = phase_Z[name] if name in phase_Z else self._phase_impedance_at_dc(name)
            for k in np.flatnonzero(~np.isfinite(impedance)).tolist():
                opened[k] = (*opened.get(k, ()), name)
        bins: Dict[Tuple[str, ...], List[int]] = {}
        for k in range(freqs.size):
            bins.setdefault(opened.get(k, ()), []).append(k)

        networks, fault = [], self.network.faults[self.fault_name]
        for names, members in bins.items():
            way = phase_network(self.network, self.fault_name, feeding, coupled, names) if names else phase
            for lost in way.without_way:
                if lost not in phase.without_way:
                    where = f" at {render_frequencies(freqs[members].tolist())}"
                    warn_source_without_phase_path(self.network.sources[lost], fault, where, stacklevel=5)
            networks.append((way, np.array(members)))
        return networks

    def _phase_impedance_at_dc(self, name: str) -> np.ndarray:
        """
        The impedance at 0 Hz of a phase conductor outside the loops, which counts only as finite or infinite.

        Parameters
        ----------
        name : str
            The branch.

        Returns
        -------
        numpy.ndarray
            One value. A reactance that does not vanish at 0 Hz stays in it,
            so nothing is said about it.
        """
        branch = self.network.branches[name]
        params = {"rho": branch.specific_earth_resistance, "l": branch.length}
        formula = branch.type.phase_impedance_formula or "0"
        return compute_impedance_array(formula, [0.0], params, dc_real_fallback=False)

    def _proxied(self, phase: PhaseNetwork) -> List[str]:
        """The branches without a declared phase impedance among those whose impedances divide the phase current."""
        looped = phase.looped
        names = phase.members if looped and phase.meshed else looped
        return sorted(name for name in names if self.network.branches[name].type.phase_impedance_formula is None)

    def _broken_shields(self, names: Sequence[str]) -> List[str]:
        """Those of some branches whose grounding conductor is declared open."""
        branches = [self.network.branches[name] for name in names]
        return sorted(
            branch.name for branch in branches
            if branch.type.grounding_conductor and branch.self_impedance and all(
                math.isinf(z.real) or math.isinf(z.imag) for z in branch.self_impedance.values())
        )

    def _coupled_spectra(
        self,
        bus_index: Dict[str, int],
        networks: List[Tuple[PhaseNetwork, np.ndarray]],
        spectra: Dict[str, np.ndarray],
        freqs: np.ndarray,
        branch_Z: Dict[str, np.ndarray],
        mutual_Z: Dict[str, np.ndarray],
        phase_Z: Dict[str, np.ndarray],
    ) -> Tuple[List[Tuple[CoupledSpectrum, np.ndarray]], Dict[str, np.ndarray]]:
        """
        Prepare the shields under the phase currents for all bins.

        Parameters
        ----------
        bus_index : dict of str to int
            Active bus name to matrix index.
        networks : list of tuple of (PhaseNetwork, numpy.ndarray)
            The ways of the phase currents and the bins they hold in, see
            :meth:`_phase_networks_by_bin`.
        spectra : dict of str to numpy.ndarray
            Spectrum of the sources that inject.
        freqs : numpy.ndarray
            Frequency of the bins in Hz.
        branch_Z, mutual_Z, phase_Z : dict of str to numpy.ndarray
            Impedance of the shields, between shield and phase conductor and
            of the phase conductors in the loops, over all bins.

        Returns
        -------
        coupled : list of tuple of (CoupledSpectrum, numpy.ndarray)
            Ready to solve blocks of the bins next to it.
        shield_currents : dict of str to numpy.ndarray
            Where they enter the currents of the observed shields.
        """
        every, rows = np.arange(freqs.size), {name: row for row, name in enumerate(self.network.branches)}
        ends = np.zeros((2, len(rows)), dtype=int)
        for name in branch_Z:
            branch = self.network.branches[name]
            ends[:, rows[name]] = bus_index[branch.from_bus], bus_index[branch.to_bus]

        shields = Conductors(
            rows={name: rows[name] for name in branch_Z},
            ends=ends,
            admittance=lambda name, bins: self._admittance_stack(branch_Z[name], bins),
            mutual={rows[name]: values for name, values in mutual_Z.items()},
            phase={},
        )
        trenches = self._spectral_trenches(branch_Z, freqs)
        kept = {name: np.zeros(freqs.size, dtype=complex) for name in self._obs_branches if name in branch_Z}
        coupled = []
        for way, bins in networks:
            loops = {rows[name]: self._resolved_z_stack(phase_Z[name], every) for name in way.looped}
            currents = np.array([spectra[name] for name in way.current_sources]).reshape(-1, freqs.size)
            coupled.append((CoupledSpectrum(way, replace(shields, phase=loops), trenches, currents, kept), bins))
        return coupled, kept

    def _spectral_trenches(self, branch_Z: Dict[str, np.ndarray], freqs: np.ndarray) -> List[SpectralTrench]:
        """What the branches of every trench couple into each other over ``freqs``."""
        every, nothing = np.arange(freqs.size), np.zeros(freqs.size, dtype=complex)
        return [
            SpectralTrench.of(group, freqs, np.stack([
                self._admittance_stack(branch_Z[name], every) if name in branch_Z else nothing
                for name in group.branches
            ], axis=1))
            for group in trench_groups(self.network)
        ]

    def _refuse_floating_buses(
        self, bus_index: Dict[str, int], bus_Z: Dict[str, np.ndarray], branch_Z: Dict[str, np.ndarray],
        freqs: np.ndarray,
    ) -> List[str]:
        """
        Refuse buses without a path to earth, as ``run_fault`` does.

        At 0 Hz alone that is no mistake, the electrodes may be capacitive,
        see :meth:`_without_direct_current`.

        Parameters
        ----------
        bus_index : dict of str to int
            Active bus name to matrix index.
        bus_Z, branch_Z : dict of str to numpy.ndarray
            Impedance of the electrodes and of the shields over all bins.
        freqs : numpy.ndarray
            Frequency of the bins in Hz; the first one is 0 Hz.

        Returns
        -------
        list of str
            The buses without such a path at 0 Hz.

        Raises
        ------
        ValueError
            If neither a bus nor any that shields join it to has an
            electrode at one of the other frequencies.
        """
        names, branches = list(bus_index), [self.network.branches[name] for name in branch_Z]
        ends = np.array([(bus_index[branch.from_bus], bus_index[branch.to_bus]) for branch in branches], dtype=int)
        closed = np.array([np.isfinite(z) for z in (*(bus_Z[name] for name in names), *branch_Z.values())])
        changes = np.flatnonzero((closed[:, 1:] != closed[:, :-1]).any(axis=0)) + 1
        at_dc: List[str] = []
        for k in np.unique([0, 1, *changes]).tolist():
            earthed, joined = np.split(closed[:, k], [len(names)])
            start, end = ends.reshape(-1, 2)[joined].T
            shields = coo_matrix((np.ones(start.size), (start, end)), shape=(len(names), len(names)))
            group = connected_components(shields, directed=False)[1]
            floating = [names[bus] for bus in np.flatnonzero(~np.isin(group, group[earthed]))]
            if k and floating:
                raise ValueError(floating_group_message(freqs[k], floating))
            at_dc = at_dc or floating
        return at_dc

    @staticmethod
    def _without_direct_current(
        networks: List[Tuple[PhaseNetwork, np.ndarray]], spectra: Dict[str, np.ndarray], floating: Sequence[str],
    ) -> List[Tuple[PhaseNetwork, np.ndarray]]:
        """
        Leave out 0 Hz if some buses have no path to earth there.

        Their potential is undefined, and a direct current into them has no
        return. A linear solver may call the matrix singular or return a
        potential from rounding, 1e18 V, that spoils the other bins as well.

        Parameters
        ----------
        networks : list of tuple of (PhaseNetwork, numpy.ndarray)
            The ways of the phase currents and the bins they hold in.
        spectra : dict of str to numpy.ndarray
            Spectrum of the sources that inject.
        floating : sequence of str
            The buses without a path to earth at 0 Hz.

        Returns
        -------
        list of tuple of (PhaseNetwork, numpy.ndarray)
            The same, without the bin at 0 Hz if there are such buses.

        Warns
        -----
        TransientModelWarning
            If the sources have a constant component, which is then missing
            in the response.
        """
        if not floating:
            return networks
        if any(abs(spectrum[0]) > 1e-9 * np.abs(spectrum).max() for spectrum in spectra.values()):
            shown = ", ".join(repr(name) for name in floating[:3]) + (", ..." if len(floating) > 3 else "")
            warnings.warn(
                f"The response of all buses and branches lacks its constant component: {len(floating)} bus(es) "
                f"({shown}) have no path to earth at 0 Hz, because the electrodes are open for direct current. "
                "Their potential is undefined there, so the FFT solver leaves out this bin, although the source "
                "waveforms have a constant component. Give one of these buses a finite resistance to earth.",
                TransientModelWarning,
                stacklevel=4,
            )
        return [(way, bins[bins > 0]) for way, bins in networks]

    def _eval_mutual_impedances(
        self, branch_Z: Dict[str, np.ndarray], freqs: List[float]
    ) -> Dict[str, np.ndarray]:
        """
        The mutual impedance of every shield that has one.

        Parameters
        ----------
        branch_Z : dict of str to numpy.ndarray
            Impedance of the shields over ``freqs``.
        freqs : list of float
            Frequencies in Hz.

        Returns
        -------
        dict of str to numpy.ndarray
            Over ``freqs``; zero where the shield is open, since a voltage
            along it drives no current there, whatever its value.

        Raises
        ------
        ValueError
            If the impedance next to a closed shield is infinite.
        """
        out: Dict[str, np.ndarray] = {}
        for name, shield in branch_Z.items():
            branch = self.network.branches[name]
            params = {"rho": branch.specific_earth_resistance, "l": branch.length}
            values = compute_impedance_array(branch.type.mutual_impedance_formula, freqs, params)
            values = np.where(np.isfinite(shield), values, 0.0)
            if not np.isfinite(values).all():
                raise ValueError(
                    f"Branch '{name}' has an infinite mutual impedance next to a closed shield. 'nan' stands for an "
                    f"open conductor; the mutual_impedance_formula of a shield without coupling is '0'."
                )
            if values.any():
                out[name] = values
        return out

    def _eval_phase_impedances(
        self, phase: PhaseNetwork, branch_Z: Dict[str, np.ndarray], freqs: List[float]
    ) -> Dict[str, np.ndarray]:
        """
        The impedance of the phase conductors in the loops.

        The rule of the stationary solver: the declared
        ``phase_impedance_formula``, else the impedance of an intact shield,
        else 1 Ohm per km.

        Parameters
        ----------
        phase : PhaseNetwork
            The ways of the phase currents.
        branch_Z : dict of str to numpy.ndarray
            Impedance of the shields over ``freqs``.
        freqs : list of float
            Frequencies in Hz.

        Returns
        -------
        dict of str to numpy.ndarray
            One entry per branch of a loop; infinite in a bin in which its
            phase conductor is open, see :meth:`_phase_networks_by_bin`.
        """
        return {name: self._eval_phase_impedance(name, freqs, branch_Z.get(name)) for name in phase.looped}

    def _eval_phase_impedance(
        self, name: str, freqs: List[float], shield: Optional[np.ndarray] = None
    ) -> np.ndarray:
        """
        The impedance of one phase conductor by the rule of :meth:`_eval_phase_impedances`.

        Parameters
        ----------
        name : str
            The branch.
        freqs : list of float
            Frequencies in Hz.
        shield : numpy.ndarray, optional
            Impedance of its shield over ``freqs``.

        Returns
        -------
        numpy.ndarray
            The impedance over ``freqs``.
        """
        branch = self.network.branches[name]
        formula = branch.type.phase_impedance_formula
        if formula is None:
            values = np.full(len(freqs), np.inf, dtype=complex) if shield is None else shield
            return np.where(np.isfinite(values), values, branch.length or 1.0)
        params = {"rho": branch.specific_earth_resistance, "l": branch.length}
        values = compute_impedance_array(formula, freqs, params)
        check_passive_impedance_array(
            values,
            np.asarray(freqs, dtype=float),
            element=f"branch '{name}' (phase impedance, transient FFT grid)",
            formula_str=formula,
            params=params,
        )
        return values

    # ------------------------------------------------------------------
    # FFT solver guards
    # ------------------------------------------------------------------

    _PERIODICITY_TOLERANCE: float = 0.01

    def _check_fft_periodicity(
        self, signals: Dict[str, np.ndarray], *, zero_pad: bool
    ) -> None:
        """Warn when the FFT window ends while the response is still ringing.

        The DFT treats the trace as one period of a periodic signal. If the
        impulse response has not decayed by the end of the solved window, the
        tail wraps around into the beginning -- which is where the user reads
        the pre-fault state. Measured on an R-parallel-L bus with a step at
        0.1 s and a 0.4 s window: 45.9 V at ``t = 0``, i.e. before the fault,
        and a post-fault peak 37 % below the state-space answer. With the
        window at 4 s the two solvers agree to 0.01 %.

        The test is deliberately crude and cheap: the last sample of the
        solved window, compared against the peak of the same signal. A
        decayed response ends near zero; a ringing one does not. It is
        evaluated on the *solved* window, so it still fires when
        ``zero_pad`` doubled the window and the response has not decayed
        even there.

        Parameters
        ----------
        signals : dict of str to numpy.ndarray
            The reconstructed EPR of every observed active bus, over the
            full solved window.
        zero_pad : bool
            Whether the window was already doubled, which changes the advice.
        """
        offenders: List[str] = []
        for name, signal in signals.items():
            peak = float(np.max(np.abs(signal))) if signal.size else 0.0
            if peak <= 0.0:
                continue
            if abs(float(signal[-1])) > self._PERIODICITY_TOLERANCE * peak:
                offenders.append(name)
        if not offenders:
            return
        shown = ", ".join(sorted(offenders)[:3])
        if len(offenders) > 3:
            shown += f", ... ({len(offenders)} buses in total)"
        remedy = (
            "Increase t_end further"
            if zero_pad
            else "Increase t_end, or pass zero_pad=True to solve on a window "
            "twice as long and report only its first half"
        )
        warnings.warn(
            f"The FFT window ends while the response is still ringing at "
            f"{shown}: the last sample is more than "
            f"{self._PERIODICITY_TOLERANCE:.0%} of the peak. The DFT is "
            f"periodic, so that tail wraps around into the start of the "
            f"trace and shows up as a potential rise before the fault and as "
            f"a peak that is too small after it (measured -37 % on an R||L "
            f"bus with a 0.4 s window). {remedy}, until t_end is well beyond "
            f"the slowest time constant of the network.",
            TransientModelWarning,
            stacklevel=4,
        )

    def _warn_about_fault_scalings(self) -> None:
        """Warn when the active fault carries per-frequency scalings.

        ``Fault.scalings`` weights the source phasors per frequency in the
        stationary solve. Both transient solvers take the source *waveform*
        as the literal injection instead -- the waveform already carries the
        spectral content, and applying a per-frequency factor on top of an
        FFT bin grid that has nothing to do with ``network.frequencies``
        would be meaningless. That is a deliberate decision, but it makes a
        factor-of-3 difference against the stationary result and was only
        ever recorded in an inline comment.
        """
        fault = self.network.faults[self.fault_name]
        scaled = {
            freq: value
            for freq, value in (fault.scalings or {}).items()
            if float(value) != 1.0
        }
        if not scaled:
            return
        shown = ", ".join(
            f"{freq:g} Hz: {value:g}" for freq, value in sorted(scaled.items())
        )
        warnings.warn(
            f"Fault '{self.fault_name}' carries scalings other than 1 "
            f"({shown}), and the transient solvers ignore them. The source "
            f"waveform passed to set_source_waveform(...) is used as the "
            f"literal injection, because the FFT bin grid is set by t_end and "
            f"dt and has no relation to network.frequencies. Scale the "
            f"waveform itself if the transient is meant to carry the same "
            f"weighting as the stationary solve.",
            TransientModelWarning,
            stacklevel=4,
        )

    def _sources_reaching_fault(
        self,
        source_names: Sequence[str],
        fault_bus: str,
    ) -> List[str]:
        """Return the sources that feed the fault.

        Mirrors
        :meth:`~groundinsight.electrical_network.ElectricalNetwork._sources_with_path_to_active_fault`,
        which filters the stationary injections the same way: galvanically
        connected to the fault bus, and of the voltage level that carries the
        fault (:func:`~groundinsight.supply.carrying_level`). The first answer comes
        from :meth:`~groundinsight.models.core_models.Network.sources_reaching`
        -- a breadth-first search over the active sub-graph -- rather than
        from the paths, so a transient study does not depend on a path set
        having been built first and does not trigger the path enumeration
        itself.

        The search walks every active branch whose two endpoints are both
        active -- exactly the graph :class:`~groundinsight.pathfinder.PathFinder`
        builds -- and *not* only the branches carrying a grounding conductor.
        A line without an earth wire still carries the phase current that
        drives the fault, which is why the stationary solver counts its
        source as feeding the fault too.

        Parameters
        ----------
        source_names : sequence of str
            Candidate source names.
        fault_bus : str
            Bus the active fault sits on (named in the warning).

        Returns
        -------
        list of str
            Those of ``source_names`` that feed the fault, in the order of
            ``network.sources``.

        Warns
        -----
        InputWarning
            Code ``TRANSIENT_SOURCE_NOT_CONNECTED`` (elements: the sources)
            when a source with a waveform has no galvanic connection to the
            fault bus, or belongs to another voltage level, and therefore
            injects nothing. A warning, not a log
            line: the result lacks that source, and the reader has to know
            (GUI4).
        """
        level = carrying_level(self.network, self.fault_name)
        joined = [name for name in self.network.sources_reaching(self.fault_name) if name in source_names]
        feeding = [name for name in joined if feeds_level(self.network.sources[name], level)]
        apart = [name for name in source_names if name not in joined]
        elsewhere = [name for name in joined if name not in feeding]
        self._warn_not_feeding(apart, f"have no galvanic connection to fault bus '{fault_bus}'")
        self._warn_not_feeding(elsewhere, f"belong to another voltage level than the fault at '{fault_bus}'")
        return feeding

    def _warn_not_feeding(self, names: List[str], reason: str) -> None:
        """Report (``TRANSIENT_SOURCE_NOT_CONNECTED``) which sources with a waveform inject nothing, and why."""
        if names:
            emit(
                InputWarning,
                f"Transient solve: source(s) {names} {reason} and do not inject, "
                f"matching the stationary solver.",
                code="TRANSIENT_SOURCE_NOT_CONNECTED",
                elements=[("source", name) for name in names],
                stacklevel=5,
            )

    @staticmethod
    def _dc_substitute_for(
        freqs: List[float],
        bus_Z: Dict[str, np.ndarray],
        branch_Z: Dict[str, np.ndarray],
        phase_Z: Optional[Dict[str, np.ndarray]] = None,
    ) -> Optional[float]:
        """Size the stand-in for elements that are a short circuit at 0 Hz.

        The FFT grid always contains a 0 Hz bin, so *every* transient run
        evaluates every formula at DC -- there is no way to sidestep it by
        choosing the frequency list, as there is in a steady-state study. An
        ordinary earthing-conductor formula such as ``(0.25 + I*0.6)*l`` is
        non-zero at DC, but a purely inductive one is exactly zero there, and
        that value is correct rather than mistaken.

        Skipping such an element would model it as an open circuit -- the
        exact opposite of a short. It is modelled with a small finite
        impedance scaled to the network instead; see
        :func:`~groundinsight.utils.impedance_calculator.dc_substitute_impedance`.

        Parameters
        ----------
        freqs : list of float
            The FFT frequency grid, in Hz.
        bus_Z : dict
            Complex impedance array per bus over ``freqs``.
        branch_Z : dict
            Complex self-impedance array per branch over ``freqs``.
        phase_Z : dict, optional
            Complex phase impedance per branch of a loop over ``freqs``. A
            shorted one gets the stand-in as well, but none of them sizes it,
            as in the stationary solver.

        Returns
        -------
        float or None
            The substitute impedance in Ohm, or ``None`` when the grid has no
            0 Hz bin or no element is shorted there.
        """
        try:
            k_dc = freqs.index(0.0)
        except ValueError:
            return None

        shorted: List[str] = []
        magnitudes: List[float] = []
        for kind, table in (("bus", bus_Z), ("branch", branch_Z)):
            for name, values in table.items():
                value = complex(values[k_dc])
                if is_short_circuit(value):
                    shorted.append(f"{kind} '{name}'")
                else:
                    magnitudes.append(abs(value))
        shorted += [
            f"branch '{name}' (phase conductor)"
            for name, values in (phase_Z or {}).items() if is_short_circuit(complex(values[k_dc]))
        ]

        if not shorted:
            return None
        return dc_substitute_impedance(
            magnitudes, shorted, context="transient FFT grid", stacklevel=5
        )

    def _eval_bus_impedances(
        self, bus_index: Dict[str, int], freqs: List[float]
    ) -> Dict[str, np.ndarray]:
        """Return a complex impedance array per active bus over ``freqs``.

        Uses the raw array entry points of the impedance calculator rather
        than the ``{frequency: ComplexNumber}`` dictionary. The values go
        straight into ``Y``, so a dictionary would be built and taken apart
        again one bin later: 490 050 model instances and 2.9 s of a 9.2 s
        solve on a 25-bus, 20 000-sample run.
        """
        out: Dict[str, np.ndarray] = {}
        freqs_arr = np.asarray(freqs, dtype=float)
        for name in bus_index:
            bus = self.network.buses[name]
            params = {"rho": bus.specific_earth_resistance}
            values = compute_impedance_array(
                bus.type.impedance_formula, freqs, params
            )
            check_passive_impedance_array(
                values,
                freqs_arr,
                element=f"bus '{name}' (grounding impedance, transient FFT grid)",
                formula_str=bus.type.impedance_formula,
                params=params,
            )
            out[name] = values
        return out

    def _eval_branch_self_impedances(
        self, bus_index: Dict[str, int], freqs: List[float]
    ) -> Dict[str, np.ndarray]:
        """Return a complex self-impedance array per active branch over ``freqs``.

        Only branches with a grounding conductor and both endpoints active
        contribute admittance; the others would behave as open circuits and
        are simply omitted from the dict.
        """
        out: Dict[str, np.ndarray] = {}
        freqs_arr = np.asarray(freqs, dtype=float)
        for name, branch in self.network.branches.items():
            if not branch.active:
                continue
            if not branch.type.grounding_conductor:
                continue
            if branch.from_bus not in bus_index or branch.to_bus not in bus_index:
                continue
            params = {
                "rho": branch.specific_earth_resistance,
                "l": branch.length,
            }
            values = compute_impedance_array(
                branch.type.self_impedance_formula, freqs, params
            )
            check_passive_impedance_array(
                values,
                freqs_arr,
                element=f"branch '{name}' (self impedance, transient FFT grid)",
                formula_str=branch.type.self_impedance_formula,
                params=params,
            )
            out[name] = values
        return out

    #: Upper bound on the FFT bins assembled and solved in one batch. Large
    #: enough that the per-call overhead of LAPACK and of the Python assembly
    #: loop is amortised, small enough that the ``(K, n, n)`` block stays in
    #: cache for small networks (512 bins of a 25-bus network are 5 MB).
    _SOLVE_BLOCK: int = 512

    #: Default byte budget for one such batch (``fft_block_bytes``). Binds
    #: from 182 buses on; below that the 512-bin cap is the smaller bound.
    _FFT_BLOCK_BYTES: int = 256 * 2**20

    @staticmethod
    def _bytes_per_bin(n_buses: int, loops: Tuple[int, int] = (0, 0)) -> int:
        """
        What one FFT bin takes in a batch.

        Parameters
        ----------
        n_buses : int
            Number of active buses, i.e. the matrix dimension.
        loops : tuple of int, optional
            Number of branches and of loops of the phase currents
            (``PhaseNetwork.loops.shape``).

        Returns
        -------
        int
            Bytes for one complex ``n x n`` matrix and, for every loop, the
            columns with its currents, potentials and voltages.
        """
        branches, count = loops
        return 16 * (n_buses**2 + count * (3 * branches + 2 * n_buses + 2 * count))

    def _fft_block_bins(
        self, n_buses: int, budget_bytes: Optional[int] = None, loops: Tuple[int, int] = (0, 0)
    ) -> int:
        """Number of FFT bins per batch for ``n_buses`` and a byte budget.

        ``K = max(1, min(_SOLVE_BLOCK, budget // per_bin))`` with
        ``per_bin`` from :meth:`_bytes_per_bin`: at most
        :attr:`_SOLVE_BLOCK` bins, at least one. The stacked solve copies one
        matrix at a time into LAPACK's work buffer, so the batch itself is the
        dominant allocation.

        Parameters
        ----------
        n_buses : int
            Number of active buses, i.e. the matrix dimension.
        budget_bytes : int, optional
            Byte budget; ``None`` uses :attr:`_FFT_BLOCK_BYTES`.
        loops : tuple of int, optional
            As for :meth:`_bytes_per_bin`.

        Returns
        -------
        int
            Bins per batch, between 1 and :attr:`_SOLVE_BLOCK`.

        Examples
        --------
        >>> study._fft_block_bins(400)  # doctest: +SKIP
        104
        """
        budget = self._FFT_BLOCK_BYTES if budget_bytes is None else budget_bytes
        per_bin = max(self._bytes_per_bin(n_buses, loops), 1)
        return int(max(1, min(self._SOLVE_BLOCK, budget // per_bin)))

    def _planned_block(self, n_buses: int, budget_bytes: Optional[int], loops: Tuple[int, int]) -> int:
        """:meth:`_fft_block_bins`, with a log line where one bin alone exceeds the budget."""
        budget, per_bin = budget_bytes or self._FFT_BLOCK_BYTES, self._bytes_per_bin(n_buses, loops)
        if per_bin > budget:
            logger.warning(
                "One frequency bin needs %.1f MiB (a dense %d x %d admittance matrix and %d loops of "
                "phase currents), more than fft_block_bytes = %.1f MiB; the FFT solver solves one bin "
                "at a time and needs about twice that.",
                per_bin / 2**20,
                n_buses,
                n_buses,
                loops[1],
                budget / 2**20,
            )
        return self._fft_block_bins(n_buses, budget_bytes, loops)

    def _solve_spectrum(
        self,
        bus_index: Dict[str, int],
        bus_Z: Dict[str, np.ndarray],
        branch_Z: Dict[str, np.ndarray],
        i_spectrum: np.ndarray,
        freqs: np.ndarray,
        *,
        block: int,
        coupled: Sequence[Tuple[CoupledSpectrum, np.ndarray]] = (),
    ) -> np.ndarray:
        """Solve ``Y(f) u(f) = i(f)`` for every FFT bin, ``block`` bins at a time.

        Each block is assembled by :meth:`_build_y_stack` and handed to
        LAPACK as one stacked ``(K, n, n)`` array. Every bin is still an
        independent LU solve, so the block size changes the memory and the
        number of calls, not a single digit of the result. A block that
        contains a singular bin is redone bin by bin, so the "skip this bin"
        rule applies to exactly that bin and not to its neighbours. Every
        block is one unit of the study's progress report: a cancel request
        is honoured before a block, the progress call follows it (GUI5).

        Parameters
        ----------
        bus_index : dict of str to int
            Active bus name to matrix index.
        bus_Z, branch_Z : dict of str to numpy.ndarray
            Impedance per element over all bins.
        i_spectrum : numpy.ndarray
            Injection per bin, shape ``(n_freqs, n)``.
        freqs : numpy.ndarray
            The bin frequencies in Hz (for messages only).
        block : int
            Bins per batch, see :meth:`_fft_block_bins`.
        coupled : sequence of tuple of (CoupledSpectrum, numpy.ndarray), optional
            The shields under the phase currents and the bins to solve them
            in, together every bin. Without them the injections act on the
            earthing system alone.

        Returns
        -------
        numpy.ndarray
            Bus voltages, shape ``(n, n_freqs)``; zero in a singular bin.
        """
        n_freqs = freqs.size
        u_spectrum = np.zeros((len(bus_index), n_freqs), dtype=complex)
        groups = electrode_groups(self.network)
        refuse_reactive_electrodes(self.network, groups)
        batches = [
            (coupling, members[start:start + block])
            for coupling, members in coupled or [(None, np.arange(n_freqs))]
            for start in range(0, members.size, block)
        ]
        self._hooks.plan(len(batches))
        for coupling, bins in batches:
            self._hooks.checkpoint()
            Y_block = self._build_y_stack(bus_index, bus_Z, branch_Z, bins)
            if groups:
                self._couple_electrodes(Y_block, groups, bus_index, bus_Z, bins, freqs)
            if coupling is None:
                potentials, solved = solve_bins(Y_block, i_spectrum[bins, :, np.newaxis])
                potentials = potentials[:, :, 0]
            else:
                potentials, solved = coupling.solve(Y_block, i_spectrum[bins], bins)
            u_spectrum[:, bins] = potentials.T
            for k in bins[~solved]:
                # Buses without a path to earth are refused or, at 0 Hz, the
                # bin is left out before; a matrix that is singular all the
                # same gives no potentials in this bin.
                logger.debug("Y(f=%g) is singular for the active fault; skipping.", freqs[k])
            del Y_block, potentials
            self._hooks.advance(f"bins {bins[0]}-{bins[-1]} of {n_freqs}")
        return u_spectrum

    def _admittance_stack(
        self, values: np.ndarray, bins: np.ndarray
    ) -> np.ndarray:
        """Turn a block of impedances into admittances, zero where unusable.

        Vectorised form of the rule :meth:`_build_y_at` applied per bin: a
        finite non-zero impedance contributes ``1/Z``; ``inf`` (a true pole,
        e.g. a capacitance at DC, or the documented ``"nan"`` open-end
        sentinel) contributes nothing, which *is* the correct physics -- no
        current flows.

        A short circuit (``Z == 0``, or a value so small that ``1/Z``
        overflows) is only reachable at the 0 Hz bin; above DC it is rejected
        by :meth:`_eval_bus_impedances` / :meth:`_eval_branch_self_impedances`.
        At 0 Hz it is legitimate physics -- an ideal inductance really is a
        short at DC -- and :meth:`_resolved_z_stack` substitutes the small
        finite stand-in of :meth:`_dc_substitute_for` for it, which reproduces
        the ideal bond to roughly five significant digits. Skipping the element
        instead would model a short as an open circuit and make the DC
        component of such a transient useless. An exact treatment requires
        merging the two buses into one, which is a modelling decision and is
        left to the user.

        Parameters
        ----------
        values : numpy.ndarray
            The element's impedance over *all* bins.
        bins : numpy.ndarray
            The bin indices of this block.

        Returns
        -------
        numpy.ndarray
            Complex admittances, one per bin of the block.
        """
        z = self._resolved_z_stack(values[bins], bins)
        usable = (z != 0) & np.isfinite(z)
        y = np.zeros_like(z)
        np.divide(1.0, z, out=y, where=usable)
        return y

    def _resolved_z_stack(
        self, values: np.ndarray, bins: np.ndarray
    ) -> np.ndarray:
        """Apply the 0 Hz stand-in over a block of bins.

        The single point where the DC substitute of
        :meth:`_dc_substitute_for` is applied. Outside the 0 Hz bin, and
        whenever the network has no DC short circuit at all, the values are
        handed back untouched -- in particular a true pole (``inf``, e.g. a
        capacitance at DC) stays ``inf`` and is treated as an open circuit
        by the callers, which is the correct physics.
        """
        z = np.array(values, dtype=complex, copy=True)
        if self._dc_substitute is None or self._dc_bin is None:
            return z
        at_dc = bins == self._dc_bin
        if not at_dc.any():
            return z
        finite = np.isfinite(z.real) & np.isfinite(z.imag)
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            admittance = np.divide(
                1.0, z, out=np.full_like(z, np.inf), where=z != 0
            )
        shorted = finite & ~(
            np.isfinite(admittance.real) & np.isfinite(admittance.imag)
        )
        z[at_dc & shorted] = complex(self._dc_substitute, 0.0)
        return z

    def _build_y_stack(
        self,
        bus_index: Dict[str, int],
        bus_Z: Dict[str, np.ndarray],
        branch_Z: Dict[str, np.ndarray],
        bins: np.ndarray,
    ) -> np.ndarray:
        """Assemble ``Y`` for a block of FFT bins as a ``(K, n, n)`` array.

        Same matrix, entry for entry, as the per-bin assembly it replaces --
        only the loop order is inverted. Before, the outer loop ran over the
        20 000 bins of a transient and the inner one over the elements, so
        the whole assembly ran in Python; now the outer loop runs over the
        elements and each contributes to all ``K`` bins in one NumPy
        operation. Measured on 25 buses and 20 000 samples: 1.9 s to 0.05 s.
        """
        n = len(bus_index)
        Y = np.zeros((bins.size, n, n), dtype=complex)
        for name, idx in bus_index.items():
            Y[:, idx, idx] += self._admittance_stack(bus_Z[name], bins)
        for name, branch in self.network.branches.items():
            if name not in branch_Z:
                continue
            y = self._admittance_stack(branch_Z[name], bins)
            fi = bus_index[branch.from_bus]
            ti = bus_index[branch.to_bus]
            Y[:, fi, fi] += y
            Y[:, ti, ti] += y
            Y[:, fi, ti] -= y
            Y[:, ti, fi] -= y
        return Y

    def _couple_electrodes(
        self,
        Y: np.ndarray,
        groups: Sequence[ElectrodeGroup],
        bus_index: Dict[str, int],
        bus_Z: Dict[str, np.ndarray],
        bins: np.ndarray,
        freqs: np.ndarray,
    ) -> None:
        """
        Enter what electrodes do to each other through the soil.

        Parameters
        ----------
        Y : numpy.ndarray
            The matrices of :meth:`_build_y_stack`, changed in place.
        groups : sequence of ElectrodeGroup
            The electrodes that influence each other.
        bus_index : dict of str to int
            Active bus name to matrix index.
        bus_Z : dict of str to numpy.ndarray
            Impedance of the electrodes over all bins.
        bins : numpy.ndarray
            The bins of ``Y``.
        freqs : numpy.ndarray
            The bin frequencies in Hz, for messages.
        """
        z = np.array([self._resolved_z_stack(bus_Z[name][bins], bins) for name in bus_index])
        closed = np.isfinite(z) & (z != 0)
        soil = CoupledElectrodes.of(groups, bus_index, z, closed, freqs[bins])
        alone = np.divide(1.0, z, out=np.zeros_like(z), where=closed)[soil.rows]
        Y[:, soil.rows, soil.rows] += (soil.own - alone).T
        Y[:, soil.first, soil.second] += soil.mutual.T

    def _build_i_stack(
        self,
        bus_index: Dict[str, int],
        source_spectra: Dict[str, np.ndarray],
        fault_bus_idx: int,
        n_freqs: int,
    ) -> np.ndarray:
        """Build the injection vectors of every bin at once, as ``(n_freqs, n)``.

        Current sources only: ``+I`` at the source bus and ``-sum(I)`` at the
        fault bus, which is the same convention the stationary solver uses.
        """
        n = len(bus_index)
        i_stack = np.zeros((n_freqs, n), dtype=complex)
        total = np.zeros(n_freqs, dtype=complex)
        for src_name, spectrum in source_spectra.items():
            src = self.network.sources[src_name]
            if src.bus not in bus_index:
                continue
            i_stack[:, bus_index[src.bus]] += spectrum
            total += spectrum
        i_stack[:, fault_bus_idx] -= total
        return i_stack

    # ------------------------------------------------------------------
    # state-space solver
    # ------------------------------------------------------------------

    def _resolve_f_eval(self, f_eval: Optional[float]) -> float:
        """Pick the frequency the lumped RLC values are read at.

        The state-space model has one set of ``R`` / ``L`` / ``C`` values, so
        one frequency of ``network.frequencies`` has to be chosen as the
        operating point. ``frequencies[0]`` would be the *list position*, not
        a physical choice: with ``[0, 50]`` it is 0 Hz, where
        ``L_src = Im(Z_src) / omega`` divides by zero, and read as a plain 0.0
        it moves the reference case's EPR from 0.24 V to 161 V purely by
        prepending a DC bin to the frequency list.

        The default is therefore the smallest strictly positive frequency,
        which is the lowest AC operating point the model was parameterised
        for. A network whose frequency list is exactly ``[0.0]`` still
        resolves to 0 Hz -- there is nothing else to choose -- and the
        divide-by-zero is caught where it happens.

        Parameters
        ----------
        f_eval : float or None
            The caller's choice, or ``None`` for the default.

        Returns
        -------
        float
            The frequency in Hz.

        Raises
        ------
        ValueError
            If the network has no frequencies, or if ``f_eval`` is not one
            of them.
        """
        frequencies = list(self.network.frequencies or [])
        if not frequencies:
            raise ValueError(
                "The network has no frequencies; the state-space solver needs "
                "at least one to read the lumped R/L/C values at."
            )
        if f_eval is None:
            positive = [freq for freq in frequencies if freq > 0.0]
            return float(min(positive)) if positive else float(min(frequencies))
        chosen = float(f_eval)
        if chosen not in frequencies:
            raise ValueError(
                f"f_eval = {chosen} Hz is not one of the network's frequencies "
                f"{frequencies}. The lumped R/L/C tables are evaluated at "
                f"exactly those frequencies, so a value in between has no "
                f"stored counterpart."
            )
        return chosen

    def _solve_state_space(
        self, *, t_end: float, dt: float, f_eval: Optional[float] = None
    ) -> ResultTransient:
        """
        Integrate the network as one linear differential equation.

        The unknowns are the currents of everything that has an inductance --
        electrodes, shields, and the loops of the phase conductors and voltage
        sources -- and the potentials of the buses with a capacitance; see
        :mod:`groundinsight.simulation._state_space`. The lumped values, the
        phase impedances and the source impedances are read at ``f_eval``.

        Parameters
        ----------
        t_end, dt : float
            Window and sample spacing in s.
        f_eval : float, optional
            Frequency at which the values are read, in Hz.

        Returns
        -------
        ResultTransient
            The observed potentials and shield currents.

        Raises
        ------
        ValueError
            If there is no waveform, a lumped value is missing or cannot be
            that of a passive element, or the network has no state.

        Warns
        -----
        InputWarning
            ``TRANSIENT_BRANCH_SKIPPED`` for grounding branches without
            ``R_self``/``L_self``, whose shields the model leaves out, and
            ``TRANSIENT_SOURCE_NOT_CONNECTED``, see :meth:`_closed_at`.
        TransientModelWarning
            ``TRANSIENT_RESISTIVE_COUPLING_IGNORED`` for purely resistive
            branches that carry mutual data.
        """
        self._require_waveforms()
        self._warn_about_fault_scalings()
        self._hooks.plan(2)
        # The state-space model treats R, L and C as frequency-independent; see
        # :meth:`_resolve_f_eval` for why this is not ``frequencies[0]``.
        f_eval = self._resolve_f_eval(f_eval)
        lumped = LumpedNetwork.read(self.network, f_eval)
        if not lumped.bus_index:
            raise ValueError("Network has no active buses.")
        fault_bus = self.network.faults[self.fault_name].bus
        if fault_bus not in lumped.bus_index:
            raise ValueError(
                f"Fault bus '{fault_bus}' is inactive or missing R."
            )
        names = list(self._source_waveforms)
        for src_name in names:
            if self.network.sources[src_name].bus not in lumped.bus_index:
                raise ValueError(
                    f"Source '{src_name}' sits on inactive or missing bus "
                    f"'{self.network.sources[src_name].bus}'; cannot include in state-space solve."
                )
        self._warn_about_lumped_values(lumped)

        ways = self._closed_at(lumped, self._sources_reaching_fault(names, fault_bus))
        phase = self._phase_network(*ways, f" at {f_eval:g} Hz")
        model = StateSpaceModel(
            self.network, lumped, phase, self._phase_impedances_at(phase, lumped), fault_bus, names
        )

        # Same grid as the FFT solver, so the two results can be compared
        # element-wise without resampling (see :func:`_time_grid`).
        t, _ = _time_grid(t_end, dt)
        signals = self._sampled_waveforms(t)
        self._hooks.advance("assembled")
        self._hooks.checkpoint()
        observed = model.run(t, np.column_stack(list(signals.values())), self._obs_buses, self._obs_branches)
        self._hooks.advance("integrated")
        potentials, currents = np.split(observed.T, [len(self._obs_buses)])
        return self._result(
            t, dict(zip(self._obs_buses, potentials, strict=True)), dict(zip(self._obs_branches, currents, strict=True)),
            signals, solver="state_space",
        )

    def _closed_at(self, lumped: LumpedNetwork, feeding: List[str]) -> Tuple[List[str], List[str], List[str]]:
        """
        What a phase current can pass at the frequency of the lumped values, as in ``run_fault``.

        Parameters
        ----------
        lumped : LumpedNetwork
            The electrodes and shields.
        feeding : list of str
            The sources that reach the fault.

        Returns
        -------
        feeding : list of str
            Those without a voltage source whose impedance is infinite there.
        coupled : list of str
            Branches whose phase conductor couples to its shield.
        opened : list of str
            Branches whose phase conductor is open there.

        Warns
        -----
        InputWarning
            ``TRANSIENT_SOURCE_NOT_CONNECTED`` for a source left out.
        """
        network, frequency = self.network, lumped.frequency
        cut = [name for name in feeding if _infinite_at(network.sources[name].source_impedance, frequency)]
        self._warn_not_feeding(cut, f"have an infinite source impedance at {frequency:g} Hz")
        return (
            [name for name in feeding if name not in cut],
            [shield.name for shield in lumped.shields if shield.mutual_resistance or shield.mutual_inductance],
            [name for name, branch in network.branches.items() if _infinite_at(branch.phase_impedance, frequency)],
        )

    def _phase_impedances_at(self, phase: PhaseNetwork, lumped: LumpedNetwork) -> Dict[str, complex]:
        """
        The impedance of the phase conductors in the loops at the frequency of the lumped values.

        Parameters
        ----------
        phase : PhaseNetwork
            The ways of the phase currents.
        lumped : LumpedNetwork
            The electrodes and shields.

        Returns
        -------
        dict of str to complex
            By the rule of :meth:`_eval_phase_impedances`. At 0 Hz a purely
            inductive conductor is a short circuit and gets the stand-in of
            the stationary solver: how a direct current divides between
            conductors without a resistance would be undefined.
        """
        out = {name: self._phase_impedance_at(name, lumped.frequency) for name in phase.looped}
        shorted = [name for name, impedance in out.items() if is_short_circuit(impedance)]
        if shorted:
            resistances = [self.network.buses[name].R[lumped.frequency] for name in lumped.bus_index]
            substitute = dc_substitute_impedance(
                resistances + [shield.resistance for shield in lumped.shields],
                [f"branch '{name}' (phase conductor)" for name in shorted],
                context="state-space solver with f_eval = 0 Hz",
                stacklevel=5,
            )
            out.update(dict.fromkeys(shorted, complex(substitute)))
        return out

    def _phase_impedance_at(self, name: str, frequency: float) -> complex:
        """
        The impedance of one phase conductor by the rule of :meth:`_eval_phase_impedances`.

        Parameters
        ----------
        name : str
            The branch.
        frequency : float
            One of the frequencies of the network, in Hz.

        Returns
        -------
        complex
            Its value in Ohm; zero only at 0 Hz.

        Raises
        ------
        ValueError
            If the impedance is zero above 0 Hz or has a negative real part.
        """
        branch = self.network.branches[name]
        kind, table, formula = "phase", branch.phase_impedance, branch.type.phase_impedance_formula
        if frequency not in (table or {}):
            kind, table, formula = "self", branch.self_impedance, branch.type.self_impedance_formula
            shielded = branch.type.grounding_conductor and frequency in (table or {})
            if not shielded or _infinite_at(table, frequency):
                return complex(branch.length or 1.0)
        impedance = {frequency: table[frequency]}
        check_passive_impedance(impedance, element=f"branch '{name}' ({kind} impedance)", formula_str=formula)
        return complex(table[frequency])

    def _warn_about_lumped_values(self, lumped: LumpedNetwork) -> None:
        """
        Name the branches the state-space model takes in part or not at all.

        Parameters
        ----------
        lumped : LumpedNetwork
            The values as read.

        Warns
        -----
        InputWarning
            ``TRANSIENT_BRANCH_SKIPPED``.
        TransientModelWarning
            ``TRANSIENT_RESISTIVE_COUPLING_IGNORED``, and ``TRANSIENT_MODEL``
            for a mutual inductance above the inductance of the shield.
        """
        for shield in lumped.shields:
            if abs(shield.mutual_inductance) > shield.inductance:
                warnings.warn(
                    f"Branch '{shield.name}' has |M_mutual| = {abs(shield.mutual_inductance):g} H larger "
                    f"than its own L_self = {shield.inductance:g} H at {lumped.frequency:g} Hz. Two "
                    f"coupled conductors cannot have a mutual inductance above "
                    f"the smaller self-inductance (k = M/sqrt(L1*L2) <= 1), so "
                    f"this is almost always a unit slip -- mH written where H "
                    f"is expected scales the coupled EPR by a factor of 1000. "
                    f"The solve continues with the values as given.",
                    TransientModelWarning,
                    stacklevel=4,
                )
        if lumped.skipped:
            emit(
                InputWarning,
                f"State-space solver skipped {len(lumped.skipped)} branches without "
                f"R_self/L_self: {lumped.skipped}",
                code="TRANSIENT_BRANCH_SKIPPED",
                elements=[("branch", name) for name in lumped.skipped],
                stacklevel=4,
            )
        if lumped.uncoupled:
            emit(
                TransientModelWarning,
                f"State-space solver ignored mutual coupling on "
                f"{len(lumped.uncoupled)} purely resistive branch(es) "
                f"(R_mutual/M_mutual set, or neighbours in a trench, but no L_self > 0): {lumped.uncoupled}. "
                f"The coupling to a phase conductor is modelled only for "
                f"shields with an inductance.",
                code="TRANSIENT_RESISTIVE_COUPLING_IGNORED",
                elements=[("branch", name) for name in lumped.uncoupled],
                stacklevel=4,
            )

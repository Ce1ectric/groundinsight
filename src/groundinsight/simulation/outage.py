# simulation/outage.py

"""
Outage / What-If Study Module.

Convenience layer on top of the ``active`` flag of
:class:`groundinsight.models.core_models.Bus` and
:class:`groundinsight.models.core_models.Branch`. An :class:`Outage` is a
named scenario that lists buses and/or branches to be deactivated; the
:func:`outage_context` context manager applies the scenario for the
duration of a ``with`` block and restores the previous state on exit, and
:func:`run_outage_study` runs ``run_fault`` for the base case and a list
of scenarios in one go and packages the results into an
:class:`OutageStudyResult` with ready-made comparison helpers.

Example (``net`` is a network that already carries a fault named ``"F1"``):

    >>> import groundinsight as gi
    >>> study = gi.run_outage_study(  # doctest: +SKIP
    ...     network=net,
    ...     fault="F1",
    ...     scenarios=[
    ...         gi.Outage(name="branch_b12_open", disabled_branches=["B12"]),
    ...         gi.Outage(name="bus5_isolated", disabled_buses=["bus5"]),
    ...     ],
    ... )
    >>> df = study.compare_buses()            # doctest: +SKIP
    >>> df_branch = study.compare_branches()  # doctest: +SKIP

Inactive elements are physically modelled as open circuits / removed nodes
in the solver (see :mod:`groundinsight.electrical_network` and
:mod:`groundinsight.pathfinder`); the outage layer does not duplicate that
logic, it only flips the ``active`` flag and re-runs the existing
``run_fault`` pipeline.
"""

from __future__ import annotations

import logging
import warnings
from contextlib import contextmanager
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

import polars as pl
from pydantic import BaseModel, Field

from groundinsight._proximity import proximity_cases, report_worst_case
from groundinsight._state import restore_on_cancel
from groundinsight.models.core_models import Network
from groundinsight.progress import StudyHooks
from groundinsight.utils.compat import warn_stacklevel


logger = logging.getLogger(__name__)


def _frequency_label(frame: pl.DataFrame, column: str) -> pl.Expr:
    """
    Render ``frequency_Hz`` as a non-null string key for the comparison join.

    ``Network.res_buses`` reports the frequency numerically and marks the RMS
    row with ``is_rms``; the RMS row therefore has ``null`` in
    ``frequency_Hz``. A ``null`` join key is not equal to itself in Polars, so
    joining the scenario frames on the raw column would silently drop every
    RMS row -- and the RMS row is the one most outage comparisons are read
    from. The label keeps the output column exactly as it was before the
    numeric change: ``"RMS"`` on the RMS row, the frequency otherwise.

    Parameters
    ----------
    frame : polars.DataFrame
        One scenario's result table.
    column : str
        Name of the frequency column.

    Returns
    -------
    polars.Expr
        The labelled column, aliased back to ``column``.
    """
    if "is_rms" in frame.columns:
        return (
            pl.when(pl.col("is_rms"))
            .then(pl.lit("RMS"))
            .otherwise(pl.col(column).cast(pl.Utf8))
            .alias(column)
        )
    return pl.col(column).cast(pl.Utf8).alias(column)


class Outage(BaseModel):
    """
    Definition of a single what-if scenario.

    An outage is described by the names of buses and/or branches that should
    be deactivated for the duration of the scenario. The names must refer to
    elements that exist in the network when the scenario is applied;
    unknown names raise ``ValueError`` at apply time.

    Attributes
    ----------
    name : str
        Unique label used in result keys and DataFrame columns.
    disabled_buses : list of str
        Names of buses to deactivate.
    disabled_branches : list of str
        Names of branches to deactivate.
    description : str, optional
        Free-form description for documentation.

    Examples
    --------
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> outage = gi.Outage(name="no_bus2", disabled_buses=["bus2"])
    >>> with gi.outage_context(net, outage):
    ...     net.buses["bus2"].active
    False
    >>> net.buses["bus2"].active
    True
    """

    name: str
    disabled_buses: List[str] = Field(default_factory=list)
    disabled_branches: List[str] = Field(default_factory=list)
    description: Optional[str] = None

    def __str__(self) -> str:
        return (
            f"Outage(name={self.name}, "
            f"disabled_buses={self.disabled_buses}, "
            f"disabled_branches={self.disabled_branches})"
        )


class OutageStudyResult(BaseModel):
    """
    Result of an outage study.

    Holds bus and branch result DataFrames per scenario (and for the base
    case, if it was included). The ``compare_*`` methods produce
    long-format Polars DataFrames suitable for plotting or further
    aggregation.

    Attributes
    ----------
    fault : str
        Name of the fault that was solved.
    base_label : str
        Label of the base scenario (typically ``"base"``).
    scenarios : list of Outage
        The scenarios in the order they were run.
    bus_results : dict of str to polars.DataFrame
        ``label -> res_buses(fault)`` for the base case (if present) and
        every scenario.
    branch_results : dict of str to polars.DataFrame
        Same as ``bus_results`` but for branch results.
    failures : dict of str to str
        Scenarios that raised, mapped to the exception text, when the study
        was run with ``on_error="record"``. They are absent from
        ``bus_results`` / ``branch_results`` and from :meth:`labels`.
        Always empty for ``on_error="raise"``, which is the default.

    Examples
    --------
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> study = gi.run_outage_study(
    ...     build_minimal(), fault="fault",
    ...     scenarios=[gi.Outage(name="no_bus2", disabled_buses=["bus2"])])
    >>> study.labels()
    ['base', 'no_bus2']
    """

    model_config = {"arbitrary_types_allowed": True}

    fault: str
    base_label: str
    scenarios: List[Outage]
    bus_results: Dict[str, pl.DataFrame] = Field(default_factory=dict)
    branch_results: Dict[str, pl.DataFrame] = Field(default_factory=dict)
    failures: Dict[str, str] = Field(default_factory=dict)

    def labels(self) -> List[str]:
        """
        Return the labels of all stored scenarios.

        The base label is included first (if present), followed by the user
        scenarios in the order they were submitted to ``run_outage_study``.

        Returns
        -------
        list of str
            Scenario labels.
        """
        order = []
        if self.base_label in self.bus_results:
            order.append(self.base_label)
        for scenario in self.scenarios:
            if scenario.name in self.bus_results:
                order.append(scenario.name)
        return order

    def compare_buses(
        self,
        *,
        against: Optional[str] = None,
        columns: Sequence[str] = ("EPR_V",),
    ) -> pl.DataFrame:
        """
        Long-format bus comparison across scenarios.

        For every ``(bus_name, frequency_Hz)`` pair the table contains one
        row per scenario per metric, plus the ``delta_vs_<against>`` and
        ``delta_pct_vs_<against>`` columns relative to the reference scenario.

        Parameters
        ----------
        against : str, optional
            Reference scenario label. Defaults to ``base_label`` if it
            exists in the result, otherwise to the first available label.
        columns : sequence of str, optional
            Bus result metrics to compare. Defaults to ``("EPR_V",)``.
            Must be column names of the per-scenario ``res_buses``
            DataFrame (e.g. ``"EPR_V"``, ``"I_bus_A"``).

        Returns
        -------
        polars.DataFrame
            Long-format frame with columns ``["bus_name", "frequency_Hz",
            "scenario", "metric", "value", "delta_vs_<ref>",
            "delta_pct_vs_<ref>"]``. ``delta_pct_vs_<ref>`` is ``null``
            wherever the reference value is 0 -- see :meth:`_compare`.

        Raises
        ------
        ValueError
            If ``against`` is not present in the stored results or if a
            requested column is missing from a scenario frame.
        """
        return self._compare(
            tables=self.bus_results,
            id_columns=("bus_name", "frequency_Hz"),
            metrics=columns,
            against=against,
        )

    def compare_branches(
        self,
        *,
        against: Optional[str] = None,
        columns: Sequence[str] = ("I_branch_A",),
    ) -> pl.DataFrame:
        """
        Long-format branch comparison across scenarios.

        Same shape as :meth:`compare_buses` but keyed by
        ``(branch_name, frequency_Hz)``.

        Parameters
        ----------
        against : str, optional
            Reference scenario label.
        columns : sequence of str, optional
            Branch result metrics to compare. Defaults to
            ``("I_branch_A",)``.

        Returns
        -------
        polars.DataFrame
            Long-format comparison frame. ``delta_pct_vs_<ref>`` is
            ``null`` wherever the reference value is 0 -- see
            :meth:`_compare`.

        Raises
        ------
        ValueError
            If ``against`` is not present in the stored results or if a
            requested column is missing from a scenario frame.
        """
        return self._compare(
            tables=self.branch_results,
            id_columns=("branch_name", "frequency_Hz"),
            metrics=columns,
            against=against,
        )

    # ----- internal helpers ---------------------------------------------------

    def _resolve_reference(
        self, tables: Dict[str, pl.DataFrame], against: Optional[str]
    ) -> str:
        """Pick the reference scenario for a comparison."""
        if against is not None:
            if against not in tables:
                raise ValueError(
                    f"Reference scenario '{against}' is not in the study result. "
                    f"Available labels: {list(tables.keys())}."
                )
            return against
        if self.base_label in tables:
            return self.base_label
        labels = list(tables.keys())
        if not labels:
            raise ValueError("OutageStudyResult contains no scenarios.")
        return labels[0]

    def _compare(
        self,
        *,
        tables: Dict[str, pl.DataFrame],
        id_columns: Tuple[str, str],
        metrics: Sequence[str],
        against: Optional[str],
    ) -> pl.DataFrame:
        """
        Build a long-format comparison frame from per-scenario result tables.

        The reference scenario provides the baseline value; absolute and
        relative deltas are computed for every other scenario. ``frequency_Hz``
        is rendered as ``Utf8`` -- ``"RMS"`` for the RMS row, the frequency
        otherwise -- because it is a *join key* here: the RMS row carries
        ``null`` in the numeric column, and joining on a null key
        would drop exactly the row an outage study is usually read from. See
        :func:`_frequency_label`.

        A zero reference value yields ``null`` in the relative column, not
        ``inf`` or ``NaN``. Zero baselines are ordinary in a grounding
        study -- an islanded station, a frequency the fault does not
        excite -- and "x % of nothing" is undefined, not infinite. The
        absolute ``delta_vs_<ref>`` column still carries the full
        information for those rows.
        """
        ref_label = self._resolve_reference(tables, against)
        if not metrics:
            raise ValueError("`columns` must contain at least one metric.")

        long_frames = []
        id_col_a, id_col_b = id_columns
        for label, df in tables.items():
            missing = [m for m in metrics if m not in df.columns]
            if missing:
                raise ValueError(
                    f"Scenario '{label}' is missing column(s) {missing}; "
                    f"available columns: {df.columns}."
                )
            sub = df.select(
                [
                    pl.col(id_col_a),
                    _frequency_label(df, id_col_b),
                    *[pl.col(m) for m in metrics],
                ]
            ).unpivot(
                index=[id_col_a, id_col_b],
                on=list(metrics),
                variable_name="metric",
                value_name="value",
            )
            sub = sub.with_columns(pl.lit(label).alias("scenario"))
            long_frames.append(sub)

        long_df = pl.concat(long_frames, how="vertical_relaxed")

        ref_df = (
            long_df.filter(pl.col("scenario") == ref_label)
            .select([id_col_a, id_col_b, "metric", pl.col("value").alias("_ref_value")])
        )
        merged = long_df.join(ref_df, on=[id_col_a, id_col_b, "metric"], how="left")
        delta = pl.col("value") - pl.col("_ref_value")
        # The relative column is only defined where the baseline is non-zero.
        # Dividing anyway produced +/-inf for "0 V in the reference, non-zero
        # in the scenario" -- the single most interesting row of an outage
        # study -- and NaN for "0 V in both", the most boring one. Both then
        # poisoned every mean()/max() over the column and sorted to the top of
        # any "largest relative change" ranking. ``null`` is the honest
        # marker: Polars aggregations skip it and it plots as a gap.
        relative = (
            pl.when(pl.col("_ref_value") == 0.0)
            .then(pl.lit(None, dtype=pl.Float64))
            .otherwise(delta / pl.col("_ref_value") * 100.0)
        )
        merged = merged.with_columns(
            delta.alias(f"delta_vs_{ref_label}"),
            relative.alias(f"delta_pct_vs_{ref_label}"),
        ).drop("_ref_value")
        return merged

    def __str__(self) -> str:
        return (
            f"OutageStudyResult(fault={self.fault}, "
            f"scenarios={[s.name for s in self.scenarios]}, "
            f"failures={len(self.failures)})"
        )


@contextmanager
def outage_context(network: Network, outage: Outage) -> Iterator[Network]:
    """
    Apply an :class:`Outage` to ``network`` for the duration of a ``with`` block.

    On entry, the ``active`` flag of the listed buses and branches is set
    to ``False``. On exit, the original ``active`` values are restored
    even if the body raises. Path information is invalidated on entry and
    on exit because both the outage and its rollback can change topology.

    Parameters
    ----------
    network : Network
        The network to mutate in place.
    outage : Outage
        Scenario describing what to deactivate.

    Yields
    ------
    Network
        The same ``network`` instance, mutated for the scenario.

    Raises
    ------
    ValueError
        If a name in ``disabled_buses`` or ``disabled_branches`` is not
        part of the network.

    Notes
    -----
    - The network's path-search memo (``network.path_cache()``, see
      :mod:`groundinsight.pathfinder`) is cleared **on exit** as well
      as on entry. Without the exit-side eviction, a multi-scenario
      outage sweep was accumulating one cache entry per scenario
      indefinitely; together with the LRU cap the cache footprint
      now matches the user-visible state of ``network``.
    - The function is **nestable**. Each level snapshots the ``active``
      flag of the elements *it* touches immediately before flipping
      them, and its exit reverts exactly those. An inner block
      therefore does not capture the already-modified outer state as
      its own baseline, and changes an inner block made to elements
      the outer one does not list survive the outer unwind. The
      snapshot is a plain local of this generator, which is all the
      nesting needs -- an earlier revision also pushed it onto a
      module-level ``_OUTAGE_BASELINE_STACK`` keyed by ``id(network)``
      that nothing ever read back, and that carried a real risk: CPython
      reuses ``id()`` after garbage collection, so the key of a
      collected network could silently name a different one.

    Examples
    --------
    Take ``bus2`` out of service for one solve; the network is restored on
    leaving the block:

    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> with gi.outage_context(net, gi.Outage(name="no_bus2", disabled_buses=["bus2"])):
    ...     result = gi.run_fault(net, "fault")
    >>> net.buses["bus2"].active, [bus.name for bus in result.buses]
    (True, ['bus1', 'bus3'])
    """
    from groundinsight.pathfinder import clear_pathfinder_cache  # local import

    unknown_buses = [b for b in outage.disabled_buses if b not in network.buses]
    if unknown_buses:
        raise ValueError(
            f"Outage '{outage.name}' references unknown buses: {unknown_buses}"
        )
    unknown_branches = [
        b for b in outage.disabled_branches if b not in network.branches
    ]
    if unknown_branches:
        raise ValueError(
            f"Outage '{outage.name}' references unknown branches: {unknown_branches}"
        )

    # Nestable baseline tracking. Snapshot the pre-flip state for *this*
    # level, *before* mutating, so an outer level that has already flipped a
    # flag to ``False`` does not see the inner level "restore" it to ``False``
    # on exit: each level only reverts what it itself changed, at the moment
    # it changed it. That is the whole mechanism -- the generator frame of
    # each nested ``with`` holds its own ``level_baseline``, so the nesting is
    # the Python call stack and needs no bookkeeping of its own.
    level_baseline = {
        "buses": {
            name: network.buses[name].active for name in outage.disabled_buses
        },
        "branches": {
            name: network.branches[name].active
            for name in outage.disabled_branches
        },
    }

    saved_paths = dict(network.paths)

    try:
        for name in outage.disabled_buses:
            network.buses[name].active = False
        for name in outage.disabled_branches:
            network.branches[name].active = False
        # The pre-existing path cache is no longer valid for the new
        # topology — drop both ``network.paths`` and the module-level
        # pathfinder cache for this network so the inner solve rebuilds
        # both. Atomic rebind keeps any external snapshot intact.
        network.paths = {}
        clear_pathfinder_cache(network)
        yield network
    finally:
        # Restore only what *this* level touched.
        for name, value in level_baseline["buses"].items():
            network.buses[name].active = value
        for name, value in level_baseline["branches"].items():
            network.branches[name].active = value
        network.paths = saved_paths
        # Drop the cache entries this context built up so the resident
        # footprint matches the externally-visible state of ``network``.
        clear_pathfinder_cache(network)


def _resolve_outage_mode(
    phase_current_mode: str, auto_parallel_coefficients: Optional[bool]
) -> str:
    """
    Resolve the deprecated ``auto_parallel_coefficients`` of the outage study.

    The alias is resolved here instead of being forwarded: ``run_fault``
    would raise its ``DeprecationWarning`` from inside the package, where
    Python's default filters hide it, rather than at the line that used the
    alias. When given, the alias wins, as it does in ``run_fault``.

    Parameters
    ----------
    phase_current_mode : str
        The mode passed to :func:`run_outage_study`.
    auto_parallel_coefficients : bool or None
        The deprecated alias; ``None`` means it was not passed.

    Returns
    -------
    str
        ``"auto"`` or ``"paths"`` (or ``phase_current_mode`` unchanged when
        the alias was not passed; ``run_fault`` validates it).
    """
    if auto_parallel_coefficients is None:
        return phase_current_mode
    replacement = "auto" if auto_parallel_coefficients else "paths"
    warnings.warn(
        f"run_outage_study(auto_parallel_coefficients="
        f"{auto_parallel_coefficients}) is deprecated; pass "
        f"phase_current_mode={replacement!r} instead. The old argument still "
        "wins when given, so this call is unaffected.",
        DeprecationWarning,
        stacklevel=warn_stacklevel(3),
    )
    return replacement


def run_outage_study(
    network: Network,
    *,
    fault: str,
    scenarios: List[Outage],
    include_base: bool = True,
    base_label: str = "base",
    auto_parallel_coefficients: Optional[bool] = None,
    phase_current_mode: str = "auto",
    redefine_paths: bool = True,
    on_error: str = "raise",
    progress: Optional[Callable[[int, int, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> OutageStudyResult:
    """
    Solve ``fault`` for the base case (optional) and a list of outage scenarios.

    Each scenario is applied via :func:`outage_context`, then ``run_fault``
    is called. Bus and branch result DataFrames are pulled out of the
    network and stored under the scenario label so that the network's own
    ``results`` dict is left in a single, reproducible state at the end of
    the study (the last scenario's solution).

    Parameters
    ----------
    network : Network
        The network to study. Must contain ``fault``.
    fault : str
        Name of the fault to solve in every scenario.
    scenarios : list of Outage
        Scenarios to run, in order.
    include_base : bool, optional
        If ``True`` (default) the base case (no outages) is solved first
        and stored under ``base_label``.
    base_label : str, optional
        Label used to identify the base case in the stored DataFrames.
        Defaults to ``"base"``.
    auto_parallel_coefficients : bool, optional
        Deprecated alias of ``phase_current_mode`` (``True`` -> ``"auto"``,
        ``False`` -> ``"paths"``); when given it wins, as in
        :func:`run_fault`, and raises a ``DeprecationWarning`` that points at
        the caller of this function. Defaults to ``None`` (not given).
    phase_current_mode : {"auto", "paths"}, optional
        Forwarded to :func:`run_fault`. Defaults to ``"auto"``, which is
        the only mode that divides the source current correctly over a
        ring or a mesh -- and an outage study is precisely where a ring
        turns into a chain and back, so a per-scenario topology change
        must not change the modelling assumption underneath it.
    redefine_paths : bool, optional
        If ``True`` (default), the pre-existing path cache on ``network``
        is dropped at the start of the study so that path definitions
        match the current topology. Each scenario then triggers its own
        path definition through :func:`run_fault`.
    on_error : {"raise", "record"}, optional
        What to do when a scenario's solve raises. ``"raise"`` (default,
        and the historic behaviour) propagates and abandons the study.
        ``"record"`` notes the scenario in
        :attr:`OutageStudyResult.failures` and carries on with the next
        one -- which is what an outage study usually wants, because the
        interesting scenarios are exactly the ones that disconnect
        something, and a scenario that isolates the fault bus or leaves a
        bus without a return path is a legitimate answer ("this outage is
        not survivable") rather than a reason to throw away the other
        twenty. The base case is *not* covered by ``"record"``: if the
        intact network does not solve, every comparison in the result
        would be against nothing.
    progress : callable, optional
        ``progress(done, total, label)``, called after the base case (label
        ``base_label``) and after every scenario (its name, a failed one
        included); ``total`` counts both. See :mod:`groundinsight.progress`.
    should_cancel : callable, optional
        Asked before the base case and before every scenario; a true answer
        raises :class:`~groundinsight.progress.StudyCancelled` and restores
        the network to the state it had when the study was called -- unlike
        a finished study, which leaves the last scenario's solution in
        place.

    Returns
    -------
    OutageStudyResult
        Aggregated result with comparison helpers.

    Raises
    ------
    ValueError
        If ``fault`` is not part of the network, if a scenario label
        collides with ``base_label``, or if ``on_error`` is not one of the
        two accepted values.
    TypeError
        If ``progress`` or ``should_cancel`` is not callable.
    StudyCancelled
        If ``should_cancel()`` returned true.

    Warns
    -----
    ModelAssumptionWarning
        What :func:`groundinsight.run_fault` warns about in a scenario;
        ``ELECTRODES_CLOSE`` once for the whole study, for the scenario with
        the largest change.

    Examples
    --------
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> study = gi.run_outage_study(
    ...     build_minimal(), fault="fault",
    ...     scenarios=[gi.Outage(name="no_bus2", disabled_buses=["bus2"])])
    >>> compared = study.compare_buses()
    >>> sorted(compared["scenario"].unique())
    ['base', 'no_bus2']
    """
    if on_error not in ("raise", "record"):
        raise ValueError(
            f"on_error must be 'raise' or 'record', got {on_error!r}."
        )
    if fault not in network.faults:
        raise ValueError(f"Fault '{fault}' is not part of network '{network.name}'.")

    seen_labels = set()
    if include_base:
        seen_labels.add(base_label)
    for scenario in scenarios:
        if scenario.name == base_label and include_base:
            raise ValueError(
                f"Scenario name '{scenario.name}' collides with the base label."
            )
        if scenario.name in seen_labels:
            raise ValueError(f"Duplicate scenario label '{scenario.name}'.")
        seen_labels.add(scenario.name)

    phase_current_mode = _resolve_outage_mode(
        phase_current_mode, auto_parallel_coefficients
    )

    bus_results: Dict[str, pl.DataFrame] = {}
    branch_results: Dict[str, pl.DataFrame] = {}
    failures: Dict[str, str] = {}

    hooks = StudyHooks(
        "run_outage_study",
        len(scenarios) + (1 if include_base else 0),
        progress,
        should_cancel,
    )

    # A cancelled study hands the network back as it was found; a finished
    # one keeps leaving the last scenario's solution in place, as documented.
    with restore_on_cancel(network), proximity_cases() as cases:
        if redefine_paths:
            network.paths = {}

        # Local import to avoid a circular dependency between simulation and
        # network_operations (network_operations imports core_models, which the
        # outage module also touches at module load time via Pydantic).
        from groundinsight.network_operations import run_fault

        if include_base:
            hooks.checkpoint()
            logger.info(
                "Outage study: solving base case for fault '%s' under label '%s'.",
                fault,
                base_label,
            )
            run_fault(
                network,
                fault=fault,
                phase_current_mode=phase_current_mode,
            )
            bus_results[base_label] = network.res_buses(fault=fault)
            branch_results[base_label] = network.res_branches(fault=fault)
            hooks.advance(base_label)

        for scenario in scenarios:
            hooks.checkpoint()
            logger.info(
                "Outage study: running scenario '%s' (%s buses, %s branches).",
                scenario.name,
                len(scenario.disabled_buses),
                len(scenario.disabled_branches),
            )
            try:
                with outage_context(network, scenario):
                    run_fault(
                        network,
                        fault=fault,
                        phase_current_mode=phase_current_mode,
                    )
                    bus_results[scenario.name] = network.res_buses(fault=fault)
                    branch_results[scenario.name] = network.res_branches(fault=fault)
            except Exception as exc:  # noqa: BLE001 -- recorded, then re-raised or not
                if on_error == "raise":
                    raise
                # ``outage_context`` has already unwound the scenario at this
                # point, so the network is intact for the next one.
                logger.warning(
                    "Outage study: scenario '%s' failed and was skipped: %s",
                    scenario.name,
                    exc,
                )
                failures[scenario.name] = str(exc)
                bus_results.pop(scenario.name, None)
                branch_results.pop(scenario.name, None)
            hooks.advance(scenario.name)

    report_worst_case(cases)
    if failures:
        logger.warning(
            "%d of %d outage scenarios failed: %s",
            len(failures),
            len(scenarios),
            ", ".join(sorted(failures)),
        )

    return OutageStudyResult(
        fault=fault,
        base_label=base_label,
        scenarios=list(scenarios),
        bus_results=bus_results,
        branch_results=branch_results,
        failures=failures,
    )

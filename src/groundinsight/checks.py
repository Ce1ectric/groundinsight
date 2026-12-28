# checks.py

"""
Pre-flight check of a network: every problem at once, as data.

``run_fault`` and the ``create_*`` factories report a problem as the *first*
``ValueError`` they meet. That suits a script, which fixes one thing and runs
again; it does not suit a form-based editor, which has to show every problem
of the network before the user presses "solve", each next to the element it
is about. Worse, a few problems are not reported at all: a branch whose end
names a bus that does not exist, or a source on such a bus, is dropped by the
solver without a word and the result reads 0 V. The editing API refuses such
a reference on an element that belongs to a network, but a network loaded
from a hand-edited project file, from a database written by another tool or
from dictionaries a script filled itself is not checked when it is loaded.

:func:`check_network` answers the editor's question. It returns a list of
:class:`~groundinsight.diagnostics.Diagnostic` records -- the same type as
``Result.diagnostics`` -- with a stable ``code`` from :data:`CHECK_CODES`, the
elements concerned and a severity:

``"error"``
    ``run_fault`` would raise, or would return an answer that does not
    describe the network (an element silently dropped).
``"warning"``
    The network solves, but part of the input has no effect or a documented
    default stands in for a missing value.

It never raises: a check that cannot run on a network malformed in some way
nobody anticipated is reported as ``CHECK_FAILED`` and the other checks still
run.

Design
------
Wherever the solver already has a validation path, the check *calls* it and
turns its exception or warning into a record, so the two cannot disagree: the
``Network.frequencies`` validator, the passivity rule
(:func:`~groundinsight.utils.impedance_calculator.check_passive_impedance`),
the formula evaluation of ``Bus``/``Branch.calculate_impedance`` (run on a
copy) and the reachability search ``Network.sources_reaching``. Package
warnings raised along the way are collected with
:func:`~groundinsight.diagnostics.collecting` and keep their own codes. The
selection of elements mirrors the solver's: only what enters the nodal system
is judged (an inactive bus may carry any impedance it likes). New code exists
only for what has no code path yet -- references to buses that do not exist,
the frequency coverage of sources, isolated buses and earthing islands without
any reference to earth.

The check is structural: it neither assembles nor solves. That keeps it cheap
enough to run after every edit (linear in elements x frequencies), and it is
also its limit -- conditions only a solve can see, such as the model
assumption behind a phase-current proxy, arrive with the result in
``Result.diagnostics``.
"""

import logging
import math
from itertools import compress, product
from typing import Any, Callable, Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np

from ._electrodes import CoupledElectrodes, ElectrodeGroup, electrode_groups
from .diagnostics import Diagnostic, collecting, unique
from .models.characteristic import extrapolation_findings
from .models.core_models import (
    Branch,
    Bus,
    Fault,
    Network,
    Source,
    validate_frequencies,
)
from .models.electrode_coupling import (
    ElectrodeCoupling,
    mismatch_finding,
    refuse_shared_electrodes,
    refuse_unknown_buses,
)
from .supply import carrying_level, fault_level, feeds_level, supply_areas
from .trench import TrenchImpedances, common_lengths, groups_in_trench, trench_members
from .utils.impedance_calculator import check_passive_impedance

logger = logging.getLogger(__name__)

__all__ = ["CHECK_CODES", "check_network"]

_ERROR = "error"
_WARNING = "warning"

CHECK_CODES: Dict[str, Tuple[str, str]] = {
    "NOT_A_NETWORK": (_ERROR, "The argument is not a Network."),
    "CHECK_FAILED": (
        _ERROR,
        "A check raised unexpectedly; that aspect of the network could not be "
        "judged.",
    ),
    "ELEMENT_INVALID": (
        _ERROR,
        "An entry of buses, branches, sources or faults is not an element of "
        "the expected type.",
    ),
    "FREQUENCIES_INVALID": (
        _ERROR,
        "The frequency list is empty or holds duplicates, non-finite or "
        "negative values.",
    ),
    "NO_ACTIVE_BUS": (_ERROR, "The network has no active bus."),
    "NO_SOURCE": (_ERROR, "The network defines no source."),
    "NO_FAULT": (_ERROR, "The network defines no fault."),
    "FAULT_UNKNOWN": (_ERROR, "The fault passed as fault= does not exist."),
    "BRANCH_UNKNOWN_BUS": (
        _ERROR,
        "A branch end names a bus that does not exist; the solver would drop "
        "the branch.",
    ),
    "BRANCH_SELF_LOOP": (
        _WARNING,
        "A branch joins a bus to itself; it carries nothing. New ones are "
        "refused, a stored network may hold one.",
    ),
    "SOURCE_UNKNOWN_BUS": (
        _ERROR,
        "A source names a bus that does not exist; the solver would ignore it.",
    ),
    "FAULT_UNKNOWN_BUS": (_ERROR, "A fault names a bus that does not exist."),
    "NEUTRAL_UNKNOWN_BUS": (
        _ERROR,
        "A neutral-point element names a bus that does not exist.",
    ),
    "NEUTRAL_FREQUENCY_MISMATCH": (
        _ERROR,
        "The neutral-point elements of one supply area name different nominal "
        "frequencies.",
    ),
    "NEUTRAL_FREQUENCY_NOT_SOLVED": (
        _WARNING,
        "The nominal frequency of a neutral-point element is not a network "
        "frequency; its capacitances are not charged.",
    ),
    "FAULT_VOLTAGE_LEVEL_AMBIGUOUS": (
        _ERROR,
        "The feeding elements of several voltage levels reach the fault bus "
        "and the fault does not say which level it is in.",
    ),
    "FAULT_BUS_INACTIVE": (_ERROR, "A fault sits on an inactive bus."),
    "SOURCE_BUS_INACTIVE": (
        _WARNING,
        "A source sits on an inactive bus and injects nothing.",
    ),
    "IMPEDANCE_MISSING": (
        _ERROR,
        "An element of the nodal system has no impedance at a network "
        "frequency.",
    ),
    "FORMULA_ERROR": (
        _ERROR,
        "An element has no stored impedance and its type formula cannot be "
        "evaluated.",
    ),
    "IMPEDANCE_NOT_PASSIVE": (
        _ERROR,
        "An impedance that is inverted is zero, too small to invert or has a "
        "negative real part.",
    ),
    "IMPEDANCE_NOT_FINITE": (_ERROR, "An impedance is NaN at a network frequency."),
    "SOURCE_FREQUENCY_NONE": (
        _ERROR,
        "A source has a value at none of the network frequencies.",
    ),
    "SOURCE_FREQUENCY_GAP": (
        _WARNING,
        "A source has no value at some network frequencies; it injects nothing "
        "there.",
    ),
    "SOURCE_FREQUENCY_OUTSIDE_NETWORK": (
        _WARNING,
        "A source has values at frequencies the network does not solve; they "
        "are ignored.",
    ),
    "SOURCE_VALUE_NOT_FINITE": (
        _ERROR,
        "A source value is NaN or infinite at a network frequency.",
    ),
    "SCALINGS_INCOMPLETE": (
        _WARNING,
        "A fault's scalings miss network frequencies, which are scaled with "
        "1.0.",
    ),
    "FAULT_NOT_REACHED": (
        _WARNING,
        "No source reaches the fault over active elements; every potential "
        "is 0 V.",
    ),
    "ISOLATED_BUS": (
        _WARNING,
        "An active bus has no active branch to any other active bus.",
    ),
    "FLOATING_ISLAND": (
        _ERROR,
        "A group of buses joined by grounding conductors has no reference to "
        "earth; its potential is undefined.",
    ),
    "TRENCH_INVALID": (
        _ERROR,
        "The values of the branches of a trench are missing or contradict each "
        "other, or their shields couple more strongly than their self "
        "impedances allow.",
    ),
    "TRENCH_WITHOUT_NEIGHBOUR": (
        _WARNING,
        "A branch names a trench but shares its section with no other branch; "
        "it couples to nothing.",
    ),
    "ELECTRODE_COUPLING_INVALID": (
        _ERROR,
        "An electrode coupling names a bus that does not exist, shares an "
        "electrode with another coupling, or its matrix does not fit the "
        "earthing impedances its buses have.",
    ),
    "ELECTRODE_MISMATCH": (
        _WARNING,
        "The earthing impedance of a bus differs from the resistance its "
        "electrode coupling was calculated with.",
    ),
}
"""Every code :func:`check_network` produces itself, mapped to its severity
(``"error"`` or ``"warning"``) and meaning. Package warnings collected during
the check (``FREQUENCY_ORDER``, ``DC_LIMIT``, ``CHARACTERISTIC_EXTRAPOLATED``)
keep their own codes. Programs
branch on the code, never on the message text."""

ElementRef = Tuple[str, str]


class _Report:
    """
    The state one :func:`check_network` call builds up.

    Holds the network, the checked fault names, the cleaned element views the
    individual checks share, and the records found so far.

    Parameters
    ----------
    network : Network
        The network under check.
    """

    def __init__(self, network: Network) -> None:
        self.network = network
        self.name = str(getattr(network, "name", "?"))
        self.records: List[Diagnostic] = []
        self.buses: Dict[str, Bus] = {}
        self.branches: Dict[str, Branch] = {}
        self.sources: Dict[str, Source] = {}
        self.faults: Dict[str, Fault] = {}
        self.couplings: Dict[str, ElectrodeCoupling] = {}
        self.frequencies: List[float] = []
        self.checked_faults: List[str] = []
        # Set by the reference checks: a topology with dangling references
        # would make the graph-based checks crash or mislead.
        self.consistent = True

    def add(self, code: str, message: str, elements: Sequence[ElementRef] = ()) -> None:
        """
        Record one problem.

        Parameters
        ----------
        code : str
            A key of :data:`CHECK_CODES`; the severity is taken from there.
        message : str
            The text shown to the user.
        elements : sequence of tuple of str, optional
            ``(kind, name)`` pairs of the elements concerned.
        """
        severity = CHECK_CODES[code][0]
        self.records.append(
            Diagnostic(
                code=code,
                severity=severity,
                category="InputWarning",
                message=message,
                elements=[(str(kind), str(name)) for kind, name in elements],
            )
        )

    def run(self, label: str, check: Callable[["_Report"], None]) -> None:
        """
        Run one check, collecting its package warnings and containing a crash.

        Parameters
        ----------
        label : str
            Human-readable name of the check, used in a ``CHECK_FAILED``
            message.
        check : callable
            ``check(report)``; adds its records to ``report``.
        """
        with collecting() as sink:
            try:
                check(self)
            except Exception as exc:  # noqa: BLE001 -- check_network never raises
                logger.debug("check %s failed", label, exc_info=True)
                self.add(
                    "CHECK_FAILED",
                    f"The {label} check could not run on network '{self.name}': "
                    f"{type(exc).__name__}: {exc}",
                    [("network", self.name)],
                )
        self.records.extend(sink)


def _render(frequencies: Sequence[float]) -> str:
    """Render a frequency list as ``"50, 250 Hz"``."""
    return ", ".join(f"{f:g}" for f in frequencies) + " Hz"


def _is_nan(value) -> bool:
    """``True`` if either part of a stored complex value is NaN."""
    return math.isnan(float(value.real)) or math.isnan(float(value.imag))


def _mapping(report: _Report, field: str, kind: str, cls: type) -> Dict[str, object]:
    """
    The well-formed entries of one element mapping of the network.

    Parameters
    ----------
    report : _Report
        Receives an ``ELEMENT_INVALID`` record per malformed entry.
    field : str
        ``"buses"``, ``"branches"``, ``"sources"`` or ``"faults"``.
    kind : str
        Element kind used in the records.
    cls : type
        The class every entry must be an instance of.

    Returns
    -------
    dict
        The entries that are instances of ``cls``, keyed by name.
    """
    raw = getattr(report.network, field, None)
    if not isinstance(raw, Mapping):
        report.add(
            "ELEMENT_INVALID",
            f"Network '{report.name}'.{field} is {type(raw).__name__}, not a "
            f"mapping of name to {cls.__name__}.",
            [("network", report.name)],
        )
        report.consistent = False
        return {}
    good: Dict[str, object] = {}
    for name, element in raw.items():
        if isinstance(element, cls):
            good[str(name)] = element
        else:
            report.add(
                "ELEMENT_INVALID",
                f"{field}['{name}'] is {type(element).__name__}, not a "
                f"{cls.__name__}.",
                [(kind, str(name))],
            )
            report.consistent = False
    return good


# --------------------------------------------------------------------------
# the checks
# --------------------------------------------------------------------------


def _check_elements(report: _Report) -> None:
    """Collect the well-formed elements; report the malformed ones."""
    report.buses = _mapping(report, "buses", "bus", Bus)
    report.branches = _mapping(report, "branches", "branch", Branch)
    report.sources = _mapping(report, "sources", "source", Source)
    report.faults = _mapping(report, "faults", "fault", Fault)
    report.couplings = _mapping(report, "electrode_couplings", "electrode_coupling", ElectrodeCoupling)


def _check_frequencies(report: _Report) -> None:
    """
    Re-check the stored list against the rules of ``Network.frequencies``.

    The rules (:func:`~groundinsight.models.core_models.validate_frequencies`)
    guard construction and assignment, but an in-place edit
    (``net.frequencies.append(50.0)``, ``.clear()``) bypasses it. The usable
    part of the list -- finite, non-negative, first occurrence -- is kept for
    the frequency-dependent checks either way.
    """
    raw = list(getattr(report.network, "frequencies", None) or [])
    try:
        validate_frequencies(list(raw))
    except (ValueError, TypeError) as exc:
        report.add("FREQUENCIES_INVALID", str(exc), [("network", report.name)])
    usable: List[float] = []
    for value in raw:
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0 and value not in usable:
            usable.append(value)
    report.frequencies = usable


def _feeding_neutrals(network) -> bool:
    """Whether a network has an active neutral-point element (it feeds a fault like a source does)."""
    neutrals = getattr(network, "neutrals", None) or {}
    return any(getattr(neutral, "active", False) for neutral in neutrals.values())


def _nothing_reaches(report: "_Report", fault: str) -> bool:
    """Whether a network with sources (and no neutral-point element) has none that reaches ``fault``."""
    return bool(
        report.sources
        and report.consistent
        and not _feeding_neutrals(report.network)
        and not report.network.sources_reaching(fault)
    )


def _check_excitation(report: _Report) -> None:
    """The network-level conditions ``run_fault`` rejects outright."""
    if not any(bus.active for bus in report.buses.values()):
        report.add(
            "NO_ACTIVE_BUS",
            f"Network '{report.name}' has no active bus, so there is no nodal "
            "system to solve.",
            [("network", report.name)],
        )
    if not report.sources and not _feeding_neutrals(report.network):
        report.add(
            "NO_SOURCE",
            f"Network '{report.name}' defines no source; every potential would "
            "be 0 V. Add one with gi.create_source(...) or "
            "gi.create_voltage_source(...).",
            [("network", report.name)],
        )
    if not report.faults:
        report.add(
            "NO_FAULT",
            f"Network '{report.name}' defines no fault. Add one with "
            "gi.create_fault(...).",
            [("network", report.name)],
        )


def _check_neutrals(report: _Report) -> bool:
    """
    Every neutral-point element stands on a bus, at a frequency the network solves.

    Parameters
    ----------
    report : _Report
        Receives ``NEUTRAL_UNKNOWN_BUS`` and ``NEUTRAL_FREQUENCY_NOT_SOLVED``.

    Returns
    -------
    bool
        ``False`` if an element names a bus that does not exist.
    """
    sound = True
    for name, neutral in (getattr(report.network, "neutrals", None) or {}).items():
        if neutral.bus not in report.buses:
            report.add(
                "NEUTRAL_UNKNOWN_BUS",
                f"Neutral '{name}' sits on bus '{neutral.bus}', which is not in "
                f"network '{report.name}'.",
                [("neutral", name), ("bus", neutral.bus)],
            )
            sound = False
        elif neutral.active and not any(
            math.isclose(neutral.nominal_frequency, f, rel_tol=1e-9) for f in report.frequencies
        ):
            report.add(
                "NEUTRAL_FREQUENCY_NOT_SOLVED",
                f"Neutral '{name}' has the nominal frequency "
                f"{neutral.nominal_frequency:g} Hz, which the network does not solve "
                f"({_render(report.frequencies)}): the capacitances of its supply area "
                "are not charged and only its harmonic currents feed a fault.",
                [("neutral", name)],
            )
    return sound


def _check_supply(report: _Report) -> None:
    """
    Neutral-point elements and voltage levels: what ``run_fault`` refuses or passes over.

    Parameters
    ----------
    report : _Report
        Receives the findings of :func:`_check_neutrals`,
        ``NEUTRAL_FREQUENCY_MISMATCH`` and ``FAULT_VOLTAGE_LEVEL_AMBIGUOUS``.
    """
    network = report.network
    if not (_check_neutrals(report) and report.consistent):
        return
    try:
        supply_areas(network)
    except ValueError as exc:
        report.add("NEUTRAL_FREQUENCY_MISMATCH", str(exc), [("network", report.name)])
        return
    for name in report.checked_faults:
        fault = report.faults[name]
        if fault.bus not in report.buses:
            continue
        try:
            fault_level(network, name)
        except ValueError as exc:
            report.add("FAULT_VOLTAGE_LEVEL_AMBIGUOUS", str(exc), [("fault", name), ("bus", fault.bus)])


def _check_references(report: _Report) -> None:
    """Every bus name an element refers to has to exist."""
    for name, branch in report.branches.items():
        for end in (branch.from_bus, branch.to_bus):
            if end not in report.buses:
                report.add(
                    "BRANCH_UNKNOWN_BUS",
                    f"Branch '{name}' connects to bus '{end}', which is not in "
                    f"network '{report.name}'. The solver would drop the branch "
                    "without a word.",
                    [("branch", name), ("bus", end)],
                )
                report.consistent = False
        if branch.from_bus == branch.to_bus and branch.from_bus in report.buses:
            report.add(
                "BRANCH_SELF_LOOP",
                f"Branch '{name}' joins bus '{branch.from_bus}' to itself and "
                "carries nothing. Move one end or remove the branch.",
                [("branch", name), ("bus", branch.from_bus)],
            )
    for name, source in report.sources.items():
        if source.bus not in report.buses:
            report.add(
                "SOURCE_UNKNOWN_BUS",
                f"Source '{name}' sits on bus '{source.bus}', which is not in "
                f"network '{report.name}'. The solver would ignore the source "
                "and report 0 V.",
                [("source", name), ("bus", source.bus)],
            )
            report.consistent = False
        elif not report.buses[source.bus].active:
            report.add(
                "SOURCE_BUS_INACTIVE",
                f"Source '{name}' sits on the inactive bus '{source.bus}' and "
                "injects nothing.",
                [("source", name), ("bus", source.bus)],
            )


def _impedance_checks(
    report: _Report,
    stored: Optional[Mapping[float, object]],
    label: str,
    elements: Sequence[ElementRef],
    *,
    formula: Optional[str],
    passive: bool,
    evaluate: Optional[Callable[[], None]],
    type_ref: Optional[ElementRef] = None,
) -> None:
    """
    Coverage, NaN and passivity of one stored impedance dictionary.

    Parameters
    ----------
    report : _Report
        Receives the records.
    stored : mapping of float to ComplexNumber or None
        The impedance dictionary as stored on the element.
    label : str
        How the element is named in messages, e.g. ``"bus 'A' (grounding
        impedance)"`` -- the solver's own spelling.
    elements : sequence of tuple of str
        Element references of the records.
    formula : str or None
        The formula the values came from, for the passivity message.
    passive : bool
        Whether the impedance is inverted by the solver (then the passivity
        rule applies; mutual impedances are never inverted).
    evaluate : callable or None
        Re-evaluates the element's formulas on a copy; called only when values
        are missing, to tell "not computed" from "cannot be computed".
    type_ref : tuple of str, optional
        ``("bus_type", name)`` or ``("branch_type", name)``, added to the
        elements of a ``FORMULA_ERROR`` record, where the type is the culprit.
    """
    stored = stored or {}
    missing = [f for f in report.frequencies if f not in stored]
    if missing:
        failure = None
        if evaluate is not None:
            try:
                evaluate()
            except Exception as exc:  # noqa: BLE001 -- reported as a record
                failure = exc
        if failure is not None:
            report.add(
                "FORMULA_ERROR",
                f"The {label} has no value at {_render(missing)}, and its "
                f"formula {formula!r} cannot be evaluated: {failure}",
                list(elements) + ([type_ref] if type_ref is not None else []),
            )
        else:
            report.add(
                "IMPEDANCE_MISSING",
                f"The {label} has no value at {_render(missing)}. Impedances "
                "are evaluated when an element is added, not at solve time; "
                "recompute them with element.calculate_impedance("
                "network.frequencies) or re-add the element.",
                elements,
            )
    present = {f: stored[f] for f in report.frequencies if f in stored}
    nan_at = [f for f, value in present.items() if _is_nan(value)]
    if nan_at:
        report.add(
            "IMPEDANCE_NOT_FINITE",
            f"The {label} is NaN at {_render(nan_at)}: a formula that failed "
            "numerically or a value written by hand. NaN poisons the whole "
            "nodal system of that frequency.",
            elements,
        )
    if passive:
        finite = {f: value for f, value in present.items() if f not in nan_at}
        try:
            check_passive_impedance(finite, element=label, formula_str=formula)
        except ValueError as exc:
            report.add("IMPEDANCE_NOT_PASSIVE", str(exc), elements)


def _check_impedances(report: _Report) -> None:
    """
    Impedances of exactly the elements the solver inverts or reads.

    Same selection as ``ElectricalNetwork._validate_frequency_coverage`` and
    ``_validate_passive_impedances``: active buses; active branches between
    two active buses (self impedance for grounding conductors, mutual impedance
    always); the source impedance of voltage sources on an active bus.
    """
    frequencies = list(report.frequencies)
    for name, bus in report.buses.items():
        if not bus.active:
            continue

        def evaluate(bus=bus) -> None:
            bus.model_copy().calculate_impedance(frequencies)

        _impedance_checks(
            report,
            bus.impedance,
            f"bus '{name}' (grounding impedance)",
            [("bus", name)],
            formula=bus.type.impedance_formula,
            passive=True,
            evaluate=evaluate,
            type_ref=("bus_type", bus.type.name),
        )

    for name, branch in report.branches.items():
        ends = (branch.from_bus, branch.to_bus)
        if not branch.active or any(
            end not in report.buses or not report.buses[end].active for end in ends
        ):
            continue

        def evaluate(branch=branch) -> None:
            branch.model_copy().calculate_impedance(frequencies)

        type_ref = ("branch_type", branch.type.name)
        if branch.type.grounding_conductor:
            _impedance_checks(
                report,
                branch.self_impedance,
                f"branch '{name}' (self impedance)",
                [("branch", name)],
                formula=branch.type.self_impedance_formula,
                passive=True,
                evaluate=evaluate,
                type_ref=type_ref,
            )
        _impedance_checks(
            report,
            branch.mutual_impedance,
            f"branch '{name}' (mutual impedance)",
            [("branch", name)],
            formula=branch.type.mutual_impedance_formula,
            passive=False,
            evaluate=evaluate,
            type_ref=type_ref,
        )

    for name, source in report.sources.items():
        if source.source_type != "voltage":
            continue
        bus = report.buses.get(source.bus)
        if bus is None or not bus.active:
            continue
        _impedance_checks(
            report,
            source.source_impedance,
            f"source '{name}' (source impedance)",
            [("source", name)],
            formula=None,
            passive=True,
            evaluate=None,
        )


def _check_characteristics(report: _Report) -> None:
    """Buses whose earthing characteristic does not cover rho or the frequencies.

    Records the solve's own ``CHARACTERISTIC_EXTRAPOLATED`` with its category,
    as a record rather than a raised warning, so a strict warnings filter does
    not turn the finding into a failed check.
    """
    for message, elements in extrapolation_findings(report.buses, report.frequencies):
        report.records.append(Diagnostic(
            code="CHARACTERISTIC_EXTRAPOLATED", severity="warning",
            category="ModelAssumptionWarning", message=message, elements=elements,
        ))


def _check_sources(report: _Report) -> None:
    """
    Frequency coverage and finiteness of every source's injection.

    A current source injects ``values[f]``, a Thevenin source ``voltage[f]``
    over ``source_impedance[f]``; a frequency without a value contributes
    nothing at that frequency, and a source covering none of them contributes
    nothing at all. The codes ``SOURCE_FREQUENCY_GAP`` and
    ``SOURCE_FREQUENCY_OUTSIDE_NETWORK`` are the ones the solve raises for the
    same conditions.
    """
    frequencies = report.frequencies
    for name, source in report.sources.items():
        mapping = source.values if source.source_type == "current" else source.voltage
        mapping = mapping or {}
        keys = []
        for key in mapping:
            try:
                keys.append(float(key))
            except (TypeError, ValueError):
                continue
        covered = [f for f in frequencies if f in keys]
        missing = [f for f in frequencies if f not in keys]
        outside = sorted(set(keys) - set(frequencies))
        what = "values" if source.source_type == "current" else "voltage"
        if frequencies and not covered:
            report.add(
                "SOURCE_FREQUENCY_NONE",
                f"Source '{name}' has {what} at {_render(sorted(keys)) if keys else 'no frequency'} "
                f"but the network is solved at {_render(frequencies)}: the "
                "source would inject nothing at all, and run_fault refuses it "
                "when it reaches the fault.",
                [("source", name)],
            )
        elif missing:
            report.add(
                "SOURCE_FREQUENCY_GAP",
                f"Source '{name}' has no {what} at {_render(missing)}; it "
                "injects nothing there.",
                [("source", name)],
            )
        if outside:
            report.add(
                "SOURCE_FREQUENCY_OUTSIDE_NETWORK",
                f"Source '{name}' has {what} at {_render(outside)}, which the "
                "network does not solve; they are ignored.",
                [("source", name)],
            )
        bad = [
            f
            for f in covered
            if not (
                math.isfinite(complex(mapping[f]).real)
                and math.isfinite(complex(mapping[f]).imag)
            )
        ]
        if bad:
            report.add(
                "SOURCE_VALUE_NOT_FINITE",
                f"Source '{name}' has a NaN or infinite {what} at "
                f"{_render(bad)}.",
                [("source", name)],
            )


def _check_faults(report: _Report) -> None:
    """Location, scalings and reachability of each checked fault."""
    frequencies = report.frequencies
    for name in report.checked_faults:
        fault = report.faults[name]
        bus = report.buses.get(fault.bus)
        if bus is None:
            report.add(
                "FAULT_UNKNOWN_BUS",
                f"Fault '{name}' sits on bus '{fault.bus}', which is not in "
                f"network '{report.name}'.",
                [("fault", name), ("bus", fault.bus)],
            )
            continue
        if not bus.active:
            report.add(
                "FAULT_BUS_INACTIVE",
                f"Fault '{name}' sits on the inactive bus '{fault.bus}'; the "
                "solver refuses it.",
                [("fault", name), ("bus", fault.bus)],
            )
            continue
        if fault.scalings:
            missing = [f for f in frequencies if f not in fault.scalings]
            if missing:
                report.add(
                    "SCALINGS_INCOMPLETE",
                    f"Fault '{name}' has no scaling at {_render(missing)}; the "
                    "sources are scaled with 1.0 there. Give every frequency a "
                    "scaling, or none at all (factor 1.0 everywhere).",
                    [("fault", name)],
                )
        if _nothing_reaches(report, name):
            report.add(
                "FAULT_NOT_REACHED",
                f"No source reaches fault '{name}' over active buses and "
                "branches; every potential would be 0 V. That is the right "
                "answer for an outage that islands the fault, and a "
                "modelling error otherwise.",
                [("fault", name)],
            )


class _UnionFind:
    """Disjoint sets over bus names, for the island search."""

    def __init__(self, names: Sequence[str]) -> None:
        self.parent = {name: name for name in names}

    def find(self, name: str) -> str:
        """Representative of ``name``'s set (with path halving)."""
        while self.parent[name] != name:
            self.parent[name] = self.parent[self.parent[name]]
            name = self.parent[name]
        return name

    def union(self, a: str, b: str) -> None:
        """Merge the sets of ``a`` and ``b``."""
        root_a, root_b = self.find(a), self.find(b)
        if root_a != root_b:
            self.parent[root_b] = root_a


def _referenced(impedance) -> bool:
    """The solver's test for a bus that ties its island to earth: finite, non-zero, not NaN."""
    if impedance is None:
        return False
    value = complex(float(impedance.real), float(impedance.imag))
    if math.isnan(value.real) or math.isnan(value.imag):
        return False
    return value != 0 and math.isfinite(value.real) and math.isfinite(value.imag)


def _closed(impedance) -> bool:
    """Whether a stored impedance lets a current pass: there is one, and it is finite."""
    return impedance is not None and math.isfinite(impedance.real) and math.isfinite(impedance.imag)


class _Islands:
    """
    The groups of buses that closed shields join at one frequency.

    Parameters
    ----------
    buses : dict of str to Bus
        The active buses.
    branches : list of Branch
        The active branches between them.
    frequency : float
        Frequency in Hz.

    Attributes
    ----------
    earthed : set of str
        One bus for every group with a reference to earth.
    """

    def __init__(self, buses: Dict[str, Bus], branches: List[Branch], frequency: float):
        joined = _UnionFind(list(buses))
        for branch in branches:
            if branch.type.grounding_conductor and _closed((branch.self_impedance or {}).get(frequency)):
                joined.union(branch.from_bus, branch.to_bus)
        self._group = {name: joined.find(name) for name in buses}
        self.earthed = {
            self._group[name] for name, bus in buses.items() if _referenced((bus.impedance or {}).get(frequency))
        }

    def floating(self, tied: Collection[str] = ()) -> List[Tuple[str, ...]]:
        """
        The groups without a reference to earth.

        Parameters
        ----------
        tied : collection of str, optional
            Buses that something else than a shield ties together.

        Returns
        -------
        list of tuple of str
            The buses of every group.
        """
        held = {self._group[bus] for bus in tied}
        held = self.earthed | held if self.earthed & held else self.earthed
        groups: Dict[str, List[str]] = {}
        for name, group in self._group.items():
            if group not in held:
                groups.setdefault(group, []).append(name)
        return [tuple(names) for names in groups.values()]


def _voltage_sources_feeding(network: Network, fault: str) -> List[Source]:
    """The voltage sources that active branches join to a fault and that belong to its voltage level."""
    try:
        level = carrying_level(network, fault)
    except ValueError:  # reported as FAULT_VOLTAGE_LEVEL_AMBIGUOUS
        level = None
    joined = [network.sources[name] for name in network.sources_reaching(fault)]
    return [source for source in joined if source.source_type == "voltage" and feeds_level(source, level)]


def _voltage_sources_by_fault(report: _Report, buses: Collection[str]) -> Dict[str, List[Source]]:
    """
    The voltage sources that feed every checked fault.

    Parameters
    ----------
    report : _Report
        The report; its network must be consistent.
    buses : collection of str
        The active buses.

    Returns
    -------
    dict of str to list of Source
        By the name of the fault, for the faults on an active bus. Without
        one a single entry with an empty name holds every voltage source.
    """
    faults = [name for name in report.checked_faults if report.faults[name].bus in buses]
    if faults:
        return {name: _voltage_sources_feeding(report.network, name) for name in faults}
    return {"": [s for s in report.sources.values() if s.source_type == "voltage" and s.bus in buses]}


def _tied_buses(report: _Report, islands: _Islands, fault: str, sources: List[Source], frequency: float) -> Set[str]:
    """
    The buses that the loops of the voltage sources tie together.

    Parameters
    ----------
    report : _Report
        The report; its network must be consistent.
    islands : _Islands
        The earthing islands at ``frequency``.
    fault : str
        Name of the fault. An empty one stands for a fault that is not there
        yet: it could tie the sources to every earthed bus.
    sources : list of Source
        The voltage sources that feed it.
    frequency : float
        Frequency in Hz; a source with an infinite impedance there ties nothing.

    Returns
    -------
    set of str
        Names of the buses.
    """
    ends = {source.bus for source in sources if _closed((source.source_impedance or {}).get(frequency))}
    return ends | ({report.faults[fault].bus} if fault else islands.earthed)


def _floating_islands(
    report: _Report, buses: Dict[str, Bus], branches: List[Branch]
) -> Dict[Tuple[str, ...], Tuple[List[float], List[str]]]:
    """
    The earthing islands without a reference to earth.

    Parameters
    ----------
    report : _Report
        The report; its network must be consistent.
    buses : dict of str to Bus
        The active buses.
    branches : list of Branch
        The active branches between them.

    Returns
    -------
    dict of tuple of str to tuple of (list of float, list of str)
        By the buses of an island the frequencies and the faults it floats
        at, the latter as in :func:`_voltage_sources_by_fault`.
    """
    islands = {frequency: _Islands(buses, branches, frequency) for frequency in report.frequencies}
    loose = [frequency for frequency, at in islands.items() if at.floating()]
    feeding = _voltage_sources_by_fault(report, buses) if loose else {}
    found: Dict[Tuple[str, ...], Tuple[Dict[float, None], Dict[str, None]]] = {}
    for frequency, (fault, sources) in product(loose, feeding.items()):
        at = islands[frequency]
        for island in at.floating(_tied_buses(report, at, fault, sources, frequency)):
            frequencies, faults = found.setdefault(island, ({}, {}))
            frequencies[frequency] = faults[fault] = None
    return {island: (list(frequencies), list(faults)) for island, (frequencies, faults) in found.items()}


def _links(report: _Report, buses: Mapping[str, Bus]) -> List[Branch]:
    """The active branches between two different ones of some buses."""
    ends = [({branch.from_bus, branch.to_bus}, branch) for branch in report.branches.values() if branch.active]
    return [branch for pair, branch in ends if len(pair) == 2 and pair <= buses.keys()]


def _check_topology(report: _Report) -> None:
    """
    Isolated buses and earthing islands without a reference to earth.

    An *earthing island* is a set of active buses joined, at one frequency, by
    active grounding conductors with a finite self impedance. An island none
    of whose buses has a finite, non-zero grounding impedance at that
    frequency has no reference to earth: its block of the nodal matrix is
    singular and its potential undefined, and the solver raises. A voltage
    source that feeds a fault ties its island to that of the fault bus,
    because its impedance closes the loop between the two.
    """
    if not report.consistent:
        return
    buses = {name: bus for name, bus in report.buses.items() if bus.active}
    branches = _links(report, buses)
    joined = {end for branch in branches for end in (branch.from_bus, branch.to_bus)}
    for name in buses:
        if name not in joined and len(buses) > 1:
            report.add(
                "ISOLATED_BUS",
                f"Bus '{name}' has no active branch to any other bus; it "
                "takes no part in the calculation.",
                [("bus", name)],
            )
    for island, (frequencies, faults) in _floating_islands(report, buses, branches).items():
        _report_floating_island(report, island, frequencies, faults)


def _report_floating_island(
    report: _Report, island: Tuple[str, ...], frequencies: List[float], faults: List[str]
) -> None:
    """Add the ``FLOATING_ISLAND`` record of one entry of :func:`_floating_islands`."""
    shown = ", ".join(f"'{bus}'" for bus in island[:5]) + (
        f" and {len(island) - 5} more" if len(island) > 5 else ""
    )
    named = [f"'{fault}'" for fault in faults if fault]
    where = f" for {', '.join(named[:5])}" if 0 < len(named) < len(report.checked_faults) else ""
    report.add(
        "FLOATING_ISLAND",
        f"Bus(es) {shown} form a group joined by grounding conductors "
        f"with no reference to earth at {_render(frequencies)}: no bus of the "
        "group has a finite, non-zero grounding impedance, so its "
        f"potential is undefined and the solve{where} fails. Give one of them an "
        "electrode, or connect the group to the rest of the network.",
        [("bus", bus) for bus in island],
    )


def _shields(report: _Report) -> Tuple[np.ndarray, np.ndarray]:
    """
    The self impedances of all branches, and which of them belong to a shield.

    Parameters
    ----------
    report : _Report
        The report; its network must be consistent.

    Returns
    -------
    tuple of (numpy.ndarray, numpy.ndarray)
        Impedance and mask per branch of the network and frequency.
    """
    branches = list(report.network.branches.values())
    z_shield = np.array([
        [complex((branch.self_impedance or {}).get(f, math.nan)) for f in report.frequencies] for branch in branches
    ])
    return z_shield, np.isfinite(z_shield) & np.array([[branch.type.grounding_conductor] for branch in branches])


def _check_trenches(report: _Report) -> None:
    """
    Trenches the solver refuses, and branches that lie in one on their own.

    Every trench is read through the functions the solver uses, one at a
    time, so all that cannot be read are reported and not only the first. A
    neighbour counts even while it is inactive: the entry is right, the
    network is just switched that way.
    """
    lying: Dict[str, List[Branch]] = {}
    for branch in report.branches.values():
        if branch.trench is not None:
            lying.setdefault(branch.trench, []).append(branch)
    if not (lying and report.consistent):
        return
    members, shields = trench_members(report.network), _shields(report)
    for name, branches in lying.items():
        try:
            groups = groups_in_trench(name, members.get(name, []))
            TrenchImpedances(groups, report.frequencies).shield_changes(*shields)
        except ValueError as exc:
            report.add("TRENCH_INVALID", str(exc), [("branch", branch.name) for branch in branches])
            continue
        for branch in compress(branches, common_lengths(branches).max(axis=1) == 0):
            report.add(
                "TRENCH_WITHOUT_NEIGHBOUR",
                f"Branch '{branch.name}' names trench '{name}', but no other branch shares its "
                "section there, so it couples to none. Check the name of the trench and, where "
                "sections follow one another along it, trench_start_km and trench_length_km.",
                [("branch", branch.name)],
            )


def _check_electrode_couplings(report: _Report) -> None:
    """
    Whether the electrode couplings fit the network.

    An error where the solver would refuse one: a bus that is not there, an
    electrode in two couplings, or resistances the impedances of the buses
    cannot carry. A warning where it would calculate, but with another
    electrode than the field program had.
    """
    couplings = report.couplings
    refused = [
        _refused(report, [name], refuse_unknown_buses, [coupling], report.buses)
        for name, coupling in couplings.items()
    ]
    refused.append(_refused(report, list(couplings), refuse_shared_electrodes, couplings.values()))
    if any(refused):
        return
    for group in electrode_groups(report.network):
        _refused(report, [group.name], _calculate_group, report, group)
    for coupling in couplings.values():
        finding = mismatch_finding(report.network, coupling)
        if finding:
            report.add("ELECTRODE_MISMATCH", *finding)


def _refused(report: _Report, names: Sequence[str], step: Callable[..., None], *args: Any) -> bool:
    """
    Take a step of the solver and report it if it raises.

    Parameters
    ----------
    report : _Report
        The report.
    names : sequence of str
        The electrode couplings that the step is about.
    step : callable
        The step.
    *args
        Its arguments.

    Returns
    -------
    bool
        Whether it raised a ``ValueError``.
    """
    try:
        step(*args)
    except ValueError as exc:
        report.add("ELECTRODE_COUPLING_INVALID", str(exc), [("electrode_coupling", name) for name in names])
        return True
    return False


def _calculate_group(report: _Report, group: ElectrodeGroup) -> None:
    """
    Calculate the entries of one coupling as the solver does.

    Parameters
    ----------
    report : _Report
        The report; its buses and frequencies are used.
    group : ElectrodeGroup
        The electrodes of the coupling that are in service.

    Raises
    ------
    ValueError
        If the impedances of the buses cannot carry the mutual resistances.
    """
    tables = [report.buses[bus].impedance or {} for bus in group.buses]
    values = np.array([
        [complex(table[f].real, table[f].imag) if table.get(f) is not None else math.nan for f in report.frequencies]
        for table in tables
    ], dtype=complex).reshape(len(tables), len(report.frequencies))
    rows = {bus: row for row, bus in enumerate(group.buses)}
    CoupledElectrodes.of([group], rows, values, np.isfinite(values), report.frequencies)


def check_network(network: Network, *, fault: Optional[str] = None) -> List[Diagnostic]:
    """
    Every problem of a network, as data, without raising.

    Runs the structural checks listed in :data:`CHECK_CODES` -- elements and
    references, frequencies, excitation, the impedances the solver will invert,
    source coverage, fault location and reachability, isolated buses,
    earthing islands without a reference to earth, trenches -- and returns all
    findings at once. Package warnings raised along the way (for example the
    ``FREQUENCY_ORDER`` warning of the frequency validator) are included with
    their own codes.

    Parameters
    ----------
    network : Network
        The network to check. It is not modified; formulas that have to be
        evaluated are evaluated on copies of the elements.
    fault : str, optional
        Restrict the fault-specific checks (location, scalings, reachability)
        to this fault. Defaults to every fault of the network. A name that is
        not a fault of the network is reported as ``FAULT_UNKNOWN``.

    Returns
    -------
    list of Diagnostic
        One record per problem, network-level ones first, then per element in
        the network's order; empty for a network that is ready to solve.
        ``severity`` is ``"error"`` where ``run_fault`` would raise or return
        an answer that does not describe the network, and ``"warning"`` where
        the network solves but part of the input has no effect or a default
        stands in.

    Notes
    -----
    The function never raises. An argument that is not a network yields a
    single ``NOT_A_NETWORK`` record; a check that crashes on an unexpected
    malformation yields ``CHECK_FAILED`` and the remaining checks still run.

    The checks are structural and cheap (no assembly, no solve), so a GUI can
    run them after every edit. Conditions that only the solve can detect --
    model assumptions such as a heuristic phase-current split -- are reported
    with the result in ``Result.diagnostics``.

    Examples
    --------
    >>> import groundinsight as gi
    >>> bus_type = gi.BusType(name="BT", system_type="MV", voltage_level=20.0,
    ...                       impedance_formula="0.01*rho")
    >>> net = gi.create_network(name="demo", frequencies=[50.0])
    >>> _ = gi.create_bus(name="b0", type=bus_type, network=net)
    >>> _ = gi.create_bus(name="b1", type=bus_type, network=net)
    >>> [(d.code, d.severity) for d in gi.check_network(net)]
    [('NO_SOURCE', 'error'), ('NO_FAULT', 'error'), ('ISOLATED_BUS', 'warning'), ('ISOLATED_BUS', 'warning')]
    """
    if not isinstance(network, Network):
        return [
            Diagnostic(
                code="NOT_A_NETWORK",
                severity=CHECK_CODES["NOT_A_NETWORK"][0],
                category="InputWarning",
                message=(
                    "check_network() needs a groundinsight Network, got "
                    f"{type(network).__name__}."
                ),
                elements=[],
            )
        ]

    report = _Report(network)
    report.run("elements", _check_elements)
    report.run("frequency", _check_frequencies)
    report.run("excitation", _check_excitation)
    report.run("reference", _check_references)
    if fault is None:
        report.checked_faults = list(report.faults)
    elif fault in report.faults:
        report.checked_faults = [fault]
    else:
        report.add(
            "FAULT_UNKNOWN",
            f"Fault '{fault}' does not exist in network '{report.name}'. "
            f"Available: {sorted(report.faults)}.",
            [("fault", fault)],
        )
    report.run("impedance", _check_impedances)
    report.run("characteristic", _check_characteristics)
    report.run("source", _check_sources)
    report.run("fault", _check_faults)
    report.run("supply", _check_supply)
    report.run("topology", _check_topology)
    report.run("trench", _check_trenches)
    report.run("electrode", _check_electrode_couplings)
    return unique(report.records)

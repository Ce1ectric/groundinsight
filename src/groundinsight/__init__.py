# groundinsight/__init__.py

"""
groundinsight package initialisation.

Re-exports the public API surface of ``groundinsight``: the SQLite
store (``Database`` and the module-level session helpers), the JSON project
file, the top-level network factory functions
(``create_network``, ``create_bus``, ``create_branch``,
``create_source``, ``create_fault``), the fault solver
(``run_fault``), the outage / what-if and inverse-rho analysis
helpers, the transient study workflow and the matplotlib plotting
helpers. All symbols re-exported here are available as
``groundinsight.<name>`` and are listed in :data:`__all__`.

This module holds no implementation: imports, ``__all__``, ``__version__``
and the PEP 562 ``__getattr__`` that resolves deprecated names, so importing
the package binds names and nothing else. Everything else lives in a module
of its own -- the logging
default and :func:`set_log_level` in ``_logging``, :func:`show_versions` in
``_versions``, the persistence in ``database.store`` and ``io.project_file``.
"""

import warnings

# Imported first on purpose: it attaches the library's NullHandler to the
# package logger before any other module of the package can log.
from ._logging import set_log_level
from ._versions import show_versions
from .database.migration import (
    MigrationReport,
    migrate_database,
    needs_migration,
)

from .models.characteristic import (
    CharacteristicProvenance,
    CharacteristicValues,
    EarthingCharacteristic,
)
from .models.electrode_coupling import ELECTRODE_COUPLING_SCHEMA, ElectrodeCoupling
from .models.core_models import (
    Branch,
    BranchType,
    Bus,
    BusType,
    ComplexNumber,
    Fault,
    IsolatedNeutral,
    LowImpedanceNeutral,
    Network,
    NetworkFrequencyOrderWarning,
    Path,
    RES_FAULT_SCHEMA,
    RES_FAULT_SCHEMA_VERSION,
    Result,
    ResultBranch,
    ResultBus,
    ResonantNeutral,
    Source,
    TransientModelWarning,
)

# The SQLite store. The ORM mirrors (``BusTypeDB`` & co.) stay an
# implementation detail of the persistence layer and are *not* re-exported;
# the public entry points are ``Database`` and the ``*_to_db`` / ``*_from_db``
# functions, which delegate to the default ``Database``.
from .database import store as _store
from .database.store import (
    Database,
    start_dbsession,
    close_dbsession,
    save_bustype_to_db,
    load_bustypes_from_db,
    save_branchtype_to_db,
    load_branchtypes_from_db,
    save_network_to_db,
    load_network_from_db,
)
from .utils.impedance_calculator import DCLimitWarning
from .diagnostics import (
    Diagnostic,
    GroundinsightWarning,
    InputWarning,
    ModelAssumptionWarning,
)
from .network_operations import (
    create_network,
    create_bus,
    create_branch,
    create_fault,
    create_source,
    create_voltage_source,
    create_isolated_neutral,
    create_resonant_neutral,
    create_low_impedance_neutral,
    create_electrode_coupling,
    build_electrical_network,
    run_fault,
    create_network_assistant,
    create_paths,
    set_active_fault,
)
from .service import solve
from .checks import check_network
from .supply import SUPPLY_AREAS_SCHEMA, supply_areas
from .trench import TRENCH_COUPLINGS_SCHEMA, trench_couplings
from .progress import StudyCancelled
from .pathfinder import (
    PathfinderSettings,
    clear_pathfinder_cache,
    get_pathfinder_cache_size,
    set_pathfinder_cache_size,
)
from .plotting import (
    plot_bus_voltages,
    plot_branch_currents,
    plot_bus_currents,
    plot_epr_transient,
    plot_branch_current_transient,
)
from .simulation.fault_sweep import (
    FAULT_SWEEP_SCHEMA,
    FaultSweepResult,
    run_fault_sweep,
)
from .simulation.outage import (
    Outage,
    OutageStudyResult,
    outage_context,
    run_outage_study,
)
from .simulation.sweep import (
    SweepPoint,
    SweepResult,
    rho_f_points,
    run_sweep,
)
from .simulation.transient import (
    ResultTransient,
    TransientStudy,
)
from .simulation import waveforms
from .io import (
    ImportDefaults,
    from_pandapower,
    preview_pandapower_import,
    read_shortcircuit_results,
    apply_shortcircuit_characteristics,
    network_from_tables,
)
from .io.project_file import (
    Project,
    load_network_from_json,
    load_project,
    project_from_json,
    project_to_json,
    save_network_to_json,
    save_project,
)
from .diagram import Diagram, DiagramEdge, DiagramMarker, DiagramNode
from .library import (
    BranchTypeDesign,
    CableDesign,
    OverheadLineDesign,
    branch_design_options,
    cable_system_type,
    design_branch_type,
    lv_cable_type,
    overhead_line_type,
    standard_branch_types,
    standard_bus_types,
)
from .analysis import (
    Cut,
    CutAnalysis,
    analyze_cuts,
    EARTH_CURRENT_SCHEMA,
    earth_current_contributions,
    BusResponse,
    bus_response,
    REFERENCE_CASES,
    ReferenceCase,
    run_reference_cases,
    classify,
    summarize,
    find_max_rho_scaling,
    find_max_rho_f_scaling,
    evaluate_max_epr_under_k,
    select_rho_f_from_catalog,
    admissible_short_circuit_current,
    check_conductor_limits,
    check_node_limits,
    check_touch_voltages,
    TOUCH_VOLTAGE_SCHEMA,
    final_temperature,
    iec60949_k,
    iec60909_m,
    kappa_from_r_to_x,
    peak_short_circuit_current,
    thermal_equivalent_current,
    resolve_fault_sc_characteristics,
    FaultShortCircuitData,
    FINAL_TEMPERATURES,
    CABLE_INSULATION_LIMITS,
    IEC60949_MATERIALS,
)


__all__ = [
    # ``session`` and ``db_session`` are deliberately *not* listed: they are
    # deprecated aliases resolved by ``__getattr__`` at the end of this module,
    # and a star import must not raise their DeprecationWarning for code that
    # never touches them. ``from groundinsight import session`` still works.
    # Core models. Every documented example builds a network out of these,
    # so they are listed: unlisted, ``gi.BusType`` would work by attribute
    # access only, ``from groundinsight import *`` would not import it, type
    # checkers would flag it, and notebooks would reach for a third spelling
    # (``from groundinsight.models.core_models import ...``).
    "Network",
    "Bus",
    "BusType",
    "CharacteristicProvenance",
    "CharacteristicValues",
    "EarthingCharacteristic",
    "Branch",
    "BranchType",
    "Fault",
    "Source",
    "IsolatedNeutral",
    "ResonantNeutral",
    "LowImpedanceNeutral",
    # Electrodes that influence each other through the soil.
    "ElectrodeCoupling",
    "ELECTRODE_COUPLING_SCHEMA",
    "Path",
    "Result",
    "ResultBus",
    "ResultBranch",
    # Column layout of Network.res_fault, the key figures of one fault.
    "RES_FAULT_SCHEMA",
    "RES_FAULT_SCHEMA_VERSION",
    "ComplexNumber",
    "create_network",
    "create_bus",
    "create_branch",
    "create_fault",
    "create_source",
    "create_voltage_source",
    "create_isolated_neutral",
    "create_resonant_neutral",
    "create_low_impedance_neutral",
    "create_electrode_coupling",
    "build_electrical_network",
    "run_fault",
    # Side-effect-free solve: same numbers as run_fault, network untouched.
    "solve",
    # Pre-flight check: every problem as a Diagnostic, never an exception.
    "check_network",
    # Voltage levels and what feeds them (neutral-point elements, charging currents).
    "supply_areas",
    "SUPPLY_AREAS_SCHEMA",
    # Which branches couple because they lie in the same trench.
    "trench_couplings",
    "TRENCH_COUPLINGS_SCHEMA",
    # Raised by a study whose should_cancel() callback returned true.
    "StudyCancelled",
    "plot_bus_voltages",
    "plot_branch_currents",
    "plot_bus_currents",
    "plot_epr_transient",
    "plot_branch_current_transient",
    "create_network_assistant",
    "create_paths",
    "set_active_fault",
    "set_log_level",
    # Path search: per-network settings (network.pathfinder_settings), the
    # memo reset, and the deprecated process-wide cache-size switch.
    "PathfinderSettings",
    "clear_pathfinder_cache",
    "get_pathfinder_cache_size",
    "set_pathfinder_cache_size",
    # Frequency-order warning.
    "NetworkFrequencyOrderWarning",
    # Transient model-scope warning.
    "TransientModelWarning",
    # DC (0 Hz) evaluation warning.
    "DCLimitWarning",
    # Structured diagnostics: common warning base, categories and the record
    # type stored in Result.diagnostics.
    "GroundinsightWarning",
    "ModelAssumptionWarning",
    "InputWarning",
    "Diagnostic",
    "Outage",
    "OutageStudyResult",
    "outage_context",
    "run_outage_study",
    "SweepPoint",
    "SweepResult",
    "rho_f_points",
    "run_sweep",
    # A fault at every bus from one factorisation per frequency.
    "FAULT_SWEEP_SCHEMA",
    "FaultSweepResult",
    "run_fault_sweep",
    "TransientStudy",
    "ResultTransient",
    "waveforms",
    "ImportDefaults",
    "from_pandapower",
    "preview_pandapower_import",
    "read_shortcircuit_results",
    "apply_shortcircuit_characteristics",
    # Networks as tables (Polars frames / CSV), pinned schema; the export is
    # Network.to_tables().
    "network_from_tables",
    "Cut",
    "CutAnalysis",
    "analyze_cuts",
    "earth_current_contributions",
    "EARTH_CURRENT_SCHEMA",
    "BusResponse",
    "bus_response",
    "REFERENCE_CASES",
    "ReferenceCase",
    "run_reference_cases",
    "classify",
    "summarize",
    "find_max_rho_scaling",
    "find_max_rho_f_scaling",
    "evaluate_max_epr_under_k",
    "select_rho_f_from_catalog",
    "admissible_short_circuit_current",
    "check_conductor_limits",
    "check_node_limits",
    "check_touch_voltages",
    "TOUCH_VOLTAGE_SCHEMA",
    "final_temperature",
    "iec60949_k",
    "iec60909_m",
    "kappa_from_r_to_x",
    "peak_short_circuit_current",
    "thermal_equivalent_current",
    "resolve_fault_sc_characteristics",
    "FaultShortCircuitData",
    "FINAL_TEMPERATURES",
    "CABLE_INSULATION_LIMITS",
    "IEC60949_MATERIALS",
    # Persistence helpers — top-level surface, listed so that type checkers
    # and ``from groundinsight import *`` see them, not only attribute access.
    "Database",
    "start_dbsession",
    "close_dbsession",
    "save_bustype_to_db",
    "load_bustypes_from_db",
    "save_branchtype_to_db",
    "load_branchtypes_from_db",
    "save_network_to_db",
    "load_network_from_db",
    "migrate_database",
    "needs_migration",
    "MigrationReport",
    "save_network_to_json",
    "load_network_from_json",
    "Project",
    "save_project",
    "load_project",
    "project_to_json",
    "project_from_json",
    "Diagram",
    "DiagramNode",
    "DiagramEdge",
    "DiagramMarker",
    "standard_branch_types",
    "standard_bus_types",
    "cable_system_type",
    "lv_cable_type",
    "overhead_line_type",
    "CableDesign",
    "OverheadLineDesign",
    "BranchTypeDesign",
    "design_branch_type",
    "branch_design_options",
    # Cross-repo convention helper.
    "show_versions",
]

# Version. This literal mirrors the *released* version. It is rewritten by
# ``scripts/release.py`` together with ``pyproject.toml`` and ``CITATION.cff``
# in one step; the three must never drift, because the release script compares
# them and aborts on disagreement. Do not bump it by hand -- the [Unreleased]
# section in CHANGELOG.md is where work for the next cut accumulates.
__version__ = "2026.12.4"


def __getattr__(name: str):
    """
    Resolve the deprecated session globals (PEP 562).

    ``session``, ``db_session``, ``engine`` and ``SessionLocal`` are
    deprecated aliases for the state of the default
    :class:`~groundinsight.Database`. They are looked up on access, with a
    ``DeprecationWarning`` that names the replacement, and are ``None`` while
    no session is started.

    Parameters
    ----------
    name : str
        The attribute that normal lookup did not find.

    Returns
    -------
    object
        See :func:`groundinsight.database.store.deprecated_attribute`.

    Raises
    ------
    AttributeError
        For every other name.
    """
    if name in _store.DEPRECATED_ATTRIBUTES:
        warnings.warn(
            _store.deprecation_message(name), DeprecationWarning, stacklevel=2
        )
        return _store.deprecated_attribute(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

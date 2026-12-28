# network_operations.py
"""
Network Operations Module.

This module provides functions for managing the electrical network, including creating networks,
buses, branches, faults, and sources. It also includes functions to build the electrical network,
define paths, and run fault calculations. These operations utilize the core models defined in
`groundinsight.models.core_models` and interact with the `Network` instance to perform necessary
calculations and updates.
"""

import logging
import warnings

from ._proximity import report_proximity
from .diagnostics import ModelAssumptionWarning, collecting, emit, unique
from .models.characteristic import report_extrapolation
from .models.core_models import (
    Network, Bus, BusType, Branch, BranchType, Fault, Source,
    IsolatedNeutral, ResonantNeutral, LowImpedanceNeutral,
)
from .models.electrode_coupling import ElectrodeCoupling
from .utils.compat import renamed_parameters, warn_stacklevel
from typing import Optional, List, Dict, Sequence


logger = logging.getLogger(__name__)


def create_network(name: str, frequencies: List, description: Optional[str] = None) -> Network:
    """
    Create a new network with the given name and description.

    Initialises a :class:`Network` instance with the specified name,
    frequency list and an optional description.

    Parameters
    ----------
    name : str
        The name of the network.
    frequencies : list of float
        Frequencies (in Hz) at which network calculations are performed.
    description : str, optional
        A brief description of the network. Defaults to ``None``.

    Returns
    -------
    Network
        A newly created :class:`Network` instance.

    Examples
    --------
    >>> import groundinsight as gi
    >>> network = gi.create_network(
    ...     name="TestNetwork",
    ...     frequencies=[50, 60],
    ...     description="A test electrical network",
    ... )
    """
    return Network(name=name, description=description, frequencies=frequencies)


def create_bus(
    name: str,
    type: BusType,
    specific_earth_resistance: Optional[float] = 100,
    description: Optional[str] = None,
    network: Optional[Network] = None,
) -> Bus:
    """
    Create a new :class:`Bus` instance and optionally add it to a network.

    If a :class:`Network` instance is provided, the bus is added to the
    network, which also triggers the impedance calculation against the
    network's frequency list.

    Parameters
    ----------
    name : str
        The name of the bus.
    type : BusType
        The type of the bus.
    specific_earth_resistance : float, optional
        The specific earth resistance for the bus (Ohm * m). Defaults to
        ``100``.
    description : str, optional
        A brief description of the bus. Defaults to ``None``.
    network : Network, optional
        The network to which the bus should be added. Defaults to ``None``.

    Returns
    -------
    Bus
        A newly created :class:`Bus` instance.

    Raises
    ------
    ValueError
        If the bus cannot be added to the provided network.

    Examples
    --------
    >>> import groundinsight as gi
    >>> bus_type = gi.BusType(
    ...     name="StandardBus", system_type="Grounded", voltage_level=110,
    ...     impedance_formula="1 + j * f / 50",
    ... )
    >>> network = gi.create_network(name="TestNetwork", frequencies=[50, 60])
    >>> bus = gi.create_bus(
    ...     name="Bus1", type=bus_type,
    ...     specific_earth_resistance=100.0, network=network,
    ... )
    >>> bus.name
    'Bus1'
    """
    bus = Bus(
        name=name,
        type=type,
        impedance={},
        specific_earth_resistance=specific_earth_resistance,
        description=description,
    )
    if network:
        network.add_bus(bus)
        # Impedance calculation is triggered within network.add_bus()
    return bus


def create_branch(
    name: str,
    type: BranchType,
    from_bus: str,
    to_bus: str,
    length: float,
    specific_earth_resistance: Optional[float] = 100,
    description: Optional[str] = None,
    network: Optional[Network] = None,
    parallel_coefficient: Optional[float] = 1.0,
    trench: Optional[str] = None,
    trench_position_m: Optional[float] = None,
    trench_start_bus: Optional[str] = None,
    trench_start_km: Optional[float] = None,
    trench_length_km: Optional[float] = None,
) -> Branch:
    """
    Create a new :class:`Branch` instance and optionally add it to a network.

    If a :class:`Network` instance is provided, the branch is added to the
    network, which also triggers the self- and mutual-impedance
    calculations against the network's frequency list.

    Parameters
    ----------
    name : str
        The name of the branch.
    type : BranchType
        The type of the branch.
    from_bus : str
        The name of the originating bus.
    to_bus : str
        The name of the terminating bus.
    length : float
        The length of the branch in km; finite and strictly positive.
    specific_earth_resistance : float, optional
        The specific earth resistance for the branch (Ohm * m). Defaults
        to ``100``.
    description : str, optional
        A brief description of the branch. Defaults to ``None``.
    network : Network, optional
        The network to which the branch should be added. Defaults to
        ``None``.
    parallel_coefficient : float, optional
        Per-branch share of the source-to-fault phase current; used by
        the path-based mutual-coupling injection. Defaults to ``1.0``.
        **Only read in the legacy phase-current mode**
        ``run_fault(..., phase_current_mode="paths")``. The default mode
        ``"auto"`` solves a reduced phase-conductor network from
        ``BranchType.phase_impedance_formula``, where the split follows from
        the phase impedances and this value is ignored.
    trench : str, optional
        Name of the trench the branch lies in. Branches of one trench couple
        inductively (:mod:`groundinsight.trench`); without a name the branch
        couples to no other one.
    trench_position_m : float, optional
        Position of the cable axis across the trench in m; the distance of
        two branches is the difference of their positions.
    trench_start_bus : str, optional
        The end of the branch at the beginning of its section of the trench.
        Defaults to the bus all branches of the trench have in common.
    trench_start_km : float, optional
        Where that section begins, in km from the beginning of the trench.
        Defaults to 0.
    trench_length_km : float, optional
        Length of the section in km. Defaults to the whole branch.

    Returns
    -------
    Branch
        A newly created :class:`Branch` instance.

    Raises
    ------
    ValueError
        If the specified ``from_bus`` or ``to_bus`` does not exist in the
        provided network, if both are the same bus, if ``length`` is not a finite positive number of
        km, or if the impedances cannot be derived from ``type``. The
        network is unchanged in every case.

    Examples
    --------
    >>> import groundinsight as gi
    >>> branch_type = gi.BranchType(
    ...     name="StandardBranch", grounding_conductor=True,
    ...     self_impedance_formula="(1 + j * f / 50)*l",
    ...     mutual_impedance_formula="(0.5 + j * f / 100)*l",
    ... )
    >>> branch = gi.create_branch(
    ...     name="Branch1", type=branch_type,
    ...     from_bus="Bus1", to_bus="Bus2", length=1.0,
    ... )
    >>> branch.name
    'Branch1'
    """
    # Validate buses if network is provided
    if network:
        if from_bus not in network.buses:
            raise ValueError(
                f"from_bus '{from_bus}' is not in the network '{network.name}'"
            )
        if to_bus not in network.buses:
            raise ValueError(
                f"to_bus '{to_bus}' is not in the network '{network.name}'"
            )

    branch = Branch(
        name=name,
        type=type,
        length=length,
        from_bus=from_bus,
        to_bus=to_bus,
        specific_earth_resistance=specific_earth_resistance,
        self_impedance={},  # Will be calculated
        mutual_impedance={},  # Will be calculated
        description=description,
        parallel_coefficient=parallel_coefficient,
        trench=trench,
        trench_position_m=trench_position_m,
        trench_start_bus=trench_start_bus,
        trench_start_km=trench_start_km,
        trench_length_km=trench_length_km,
    )
    if network:
        network.add_branch(branch)
        # Impedance calculations are triggered within network.add_branch()
    return branch


def create_fault(
    name: str,
    bus: str,
    scalings: Optional[Dict] = None,
    active: bool = False,
    description: Optional[str] = None,
    network: Optional[Network] = None,
    t_k_s: Optional[float] = None,
    n_factor: float = 1.0,
    voltage_level: Optional[float] = None,
) -> Fault:
    """
    Create a new :class:`Fault` instance and optionally add it to a network.

    If a :class:`Network` instance is provided, the fault is added to the
    network. If ``active=True``, the fault becomes the currently active
    fault in the network.

    Parameters
    ----------
    name : str
        The name of the fault.
    bus : str
        The name of the bus where the fault occurs.
    scalings : dict of float to float, optional
        Factor applied to the source currents, per frequency. ``None`` (the
        default) or ``{}`` means 1.0 at every frequency. A frequency missing
        from a non-empty mapping is scaled with 1.0 as well -- full
        contribution, not zero -- and ``run_fault`` announces the incomplete
        mapping once per run (``InputWarning`` ``SCALINGS_INCOMPLETE``). Give
        ``0.0`` to exclude a frequency from this fault.
    active : bool, optional
        Whether to activate the fault immediately upon creation. Defaults
        to ``False``.
    description : str, optional
        A brief description of the fault. Defaults to ``None``.
    network : Network, optional
        The network to which the fault should be added. Defaults to
        ``None``.
    t_k_s : float, optional
        IEC 60909-0 short-circuit duration ``T_k`` in seconds. When set,
        :func:`groundinsight.check_conductor_limits` can derive the
        thermal rating without an explicit ``t_k`` argument.
    n_factor : float, default 1.0
        IEC 60909-0 AC heat factor ``n``. Keep the default ``1.0`` for
        far-from-generator faults, which is the normal case in grounding
        studies.
    voltage_level : float, optional
        Voltage level in kV of the system the fault is in; needed only where
        several fed levels meet at the fault bus.

    Returns
    -------
    Fault
        A newly created :class:`Fault` instance.

    Raises
    ------
    ValueError
        If the specified bus does not exist in the provided network, if
        ``t_k_s`` is not a positive duration, if ``n_factor`` lies
        outside ``(0, 1]``, or if ``active=True`` is passed without a
        network. The network is unchanged in every case.

    Examples
    --------
    >>> import groundinsight as gi
    >>> bus_type = gi.BusType(
    ...     name="StandardBus", system_type="Grounded", voltage_level=110,
    ...     impedance_formula="1 + j * f / 50",
    ... )
    >>> network = gi.create_network(name="TestNetwork", frequencies=[50, 60])
    >>> _ = gi.create_bus(name="Bus1", type=bus_type, network=network)
    >>> fault = gi.create_fault(
    ...     name="Fault1", bus="Bus1",
    ...     scalings={50: 1.0, 60: 0.8},
    ...     active=True, network=network,
    ... )
    >>> fault.name
    'Fault1'
    """
    if active and network is None:
        raise ValueError(
            f"create_fault(name='{name}', active=True) needs a network: a "
            "fault can only be the active one *in* a network. Pass "
            "network=..., or leave active=False and call "
            "network.set_active_fault(...) once the fault has been added."
        )
    if network and bus not in network.buses:
        raise ValueError(f"bus '{bus}' is not in the network '{network.name}'")

    fault = Fault(
        name=name,
        description=description,
        bus=bus,
        scalings=scalings,
        t_k_s=t_k_s,
        n_factor=n_factor,
        voltage_level=voltage_level,
    )

    if network:
        network.add_fault(fault)

    if active:
        network.set_active_fault(name)

    return fault


@renamed_parameters(fault_name="fault")
def set_active_fault(
    network: Network, fault: str, keep_results: bool = False
) -> None:
    """Activate ``fault`` on ``network`` and deactivate the others.

    Thin wrapper around :meth:`Network.set_active_fault` so the
    ``keep_results=`` keyword is reachable from the public top-level
    API surface (``gi.set_active_fault(net, "F1", keep_results=True)``)
    rather than only via the bound method on the :class:`Network`
    instance.

    Parameters
    ----------
    network : Network
        The network to operate on.
    fault : str
        The name of the fault to activate. The former keyword
        ``fault_name`` is accepted as a deprecated alias.
    keep_results : bool, default ``False``
        Forwarded to :meth:`Network.set_active_fault`. If ``True``,
        any previously cached :class:`Result` for ``fault`` is
        preserved so a notebook can re-plot the existing solve
        without recomputing it.

    Raises
    ------
    ValueError
        If the specified fault does not exist in ``network``.

    Notes
    -----
    Exposes the ``keep_results`` keyword at the top-level API surface
    where it would otherwise only be reachable as a bound method.

    Examples
    --------
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> _ = gi.create_fault(name="near", bus="bus2", scalings={50.0: 1.0}, network=net)
    >>> gi.set_active_fault(net, "near")
    >>> net.active_fault, net.faults["near"].active, net.faults["fault"].active
    ('near', True, False)
    """
    network.set_active_fault(fault, keep_results=keep_results)


def create_source(
    name: str,
    bus: str,
    values: Dict,
    description: Optional[str] = None,
    network: Optional[Network] = None,
    i_k_a: Optional[float] = None,
    r_to_x: Optional[float] = None,
    kappa: Optional[float] = None,
    voltage_level: Optional[float] = None,
) -> Source:
    """
    Create a new current :class:`Source` and optionally add it to a network.

    Parameters
    ----------
    name : str
        The name of the source.
    bus : str
        The name of the bus where the source is located.
    values : dict of float to ComplexNumber or complex or float
        Frequency-resolved injected current. Real numbers are auto-promoted
        to :class:`ComplexNumber`.
    description : str, optional
        A brief description of the source. Defaults to ``None``.
    network : Network, optional
        The network to which the source should be added. Defaults to
        ``None``.
    i_k_a : float, optional
        Initial symmetrical short-circuit current ``I_k''`` in amperes
        contributed by this source. Metadata for the IEC 60909
        characteristics; the solve keeps using ``values``.
    r_to_x : float, optional
        ``R/X`` ratio of the short-circuit loop, used to derive ``kappa``
        when the latter is not given.
    kappa : float, optional
        IEC 60909-0 peak factor. Takes precedence over ``r_to_x``.
    voltage_level : float, optional
        Nominal voltage in kV of the system the source feeds; ``None`` feeds
        every fault the source reaches.

    Returns
    -------
    Source
        A newly created :class:`Source` instance with
        ``source_type='current'``.

    Raises
    ------
    ValueError
        If the specified bus does not exist in the provided network, or if
        any of the IEC 60909 quantities is outside its physical range.

    Examples
    --------
    >>> import groundinsight as gi
    >>> bus_type = gi.BusType(
    ...     name="StandardBus", system_type="Grounded", voltage_level=110,
    ...     impedance_formula="1 + j * f / 50",
    ... )
    >>> network = gi.create_network(name="TestNetwork", frequencies=[50, 60])
    >>> _ = gi.create_bus(name="Bus1", type=bus_type, network=network)
    >>> source = gi.create_source(
    ...     name="Source1", bus="Bus1",
    ...     values={50: 10 + 5j, 60: 15 + 7j},
    ...     network=network,
    ... )
    >>> source.name
    'Source1'
    """
    if network and bus not in network.buses:
        raise ValueError(f"bus '{bus}' is not in the network '{network.name}'")

    source = Source(
        name=name,
        description=description,
        bus=bus,
        values=values,
        i_k_a=i_k_a,
        r_to_x=r_to_x,
        kappa=kappa,
        voltage_level=voltage_level,
    )
    if network:
        network.add_source(source)
    return source


def create_isolated_neutral(
    name: str,
    bus: str,
    voltage_level: float,
    remaining_capacitive_current: float = 0.0,
    harmonic_currents: Optional[Dict] = None,
    nominal_frequency: float = 50.0,
    description: Optional[str] = None,
    network: Optional[Network] = None,
) -> IsolatedNeutral:
    """
    Create an :class:`IsolatedNeutral` and optionally add it to a network.

    Parameters
    ----------
    name : str
        The name of the element.
    bus : str
        The bus at which the neutral of the system is.
    voltage_level : float
        Nominal line-to-line voltage of the system in kV.
    remaining_capacitive_current : float, optional
        Capacitive earth-fault current in A of the part of the system that
        is not modelled. Defaults to 0.
    harmonic_currents : dict of float to complex, optional
        Fault current in A at frequencies other than the nominal one.
        Defaults to none.
    nominal_frequency : float, optional
        Frequency of the system in Hz. Defaults to 50.
    description : str, optional
        A brief description.
    network : Network, optional
        The network to add the element to.

    Returns
    -------
    IsolatedNeutral
        The new element.

    Raises
    ------
    ValueError
        If the bus is not in the network, if the name is taken, or if a
        value is outside its range.

    Examples
    --------
    >>> import groundinsight as gi
    >>> neutral = gi.create_isolated_neutral(name="20 kV", bus="UW", voltage_level=20.0)
    >>> neutral.voltage_level
    20.0
    """
    neutral = IsolatedNeutral(
        name=name, description=description, bus=bus, voltage_level=voltage_level,
        remaining_capacitive_current=remaining_capacitive_current,
        harmonic_currents=harmonic_currents or {}, nominal_frequency=nominal_frequency,
    )
    if network:
        network.add_neutral(neutral)
    return neutral


def create_resonant_neutral(
    name: str,
    bus: str,
    voltage_level: float,
    coil_current: float,
    active_residual_current: float = 0.0,
    remaining_capacitive_current: float = 0.0,
    harmonic_currents: Optional[Dict] = None,
    nominal_frequency: float = 50.0,
    description: Optional[str] = None,
    network: Optional[Network] = None,
) -> ResonantNeutral:
    """
    Create a :class:`ResonantNeutral` (arc-suppression coil) and optionally add it to a network.

    Parameters
    ----------
    name : str
        The name of the element.
    bus : str
        The bus at which the coil is connected.
    voltage_level : float
        Nominal line-to-line voltage of the system in kV.
    coil_current : float
        Current of the coil in A at the nominal voltage and frequency.
    active_residual_current : float, optional
        Watt residual current in A. Defaults to 0.
    remaining_capacitive_current : float, optional
        Capacitive earth-fault current in A of the part of the system that
        is not modelled. Defaults to 0.
    harmonic_currents : dict of float to complex, optional
        Residual current in A at frequencies other than the nominal one.
        Defaults to none.
    nominal_frequency : float, optional
        Frequency of the system in Hz. Defaults to 50.
    description : str, optional
        A brief description.
    network : Network, optional
        The network to add the element to.

    Returns
    -------
    ResonantNeutral
        The new element.

    Raises
    ------
    ValueError
        If the bus is not in the network, if the name is taken, or if a
        value is outside its range.

    Examples
    --------
    >>> import groundinsight as gi
    >>> coil = gi.create_resonant_neutral(name="coil", bus="UW", voltage_level=20.0, coil_current=28.6)
    >>> coil.coil_current
    28.6
    """
    neutral = ResonantNeutral(
        name=name, description=description, bus=bus, voltage_level=voltage_level,
        coil_current=coil_current, active_residual_current=active_residual_current,
        remaining_capacitive_current=remaining_capacitive_current,
        harmonic_currents=harmonic_currents or {}, nominal_frequency=nominal_frequency,
    )
    if network:
        network.add_neutral(neutral)
    return neutral


def create_electrode_coupling(
    name: str,
    buses: Sequence[str],
    resistance_Ohm: Sequence[Sequence[float]],
    rho_Ohm_m: Optional[Sequence[float]] = None,
    description: Optional[str] = None,
    network: Optional[Network] = None,
) -> ElectrodeCoupling:
    """
    Create an :class:`ElectrodeCoupling` and optionally add it to a network.

    For a resistance matrix from any field program. With groundfield,
    :func:`groundinsight.integrations.groundfield.adapt` calculates the matrix
    and enters it.

    Parameters
    ----------
    name : str
        Name of the group of electrodes.
    buses : sequence of str
        The buses of the electrodes.
    resistance_Ohm : sequence of sequence of float
        ``resistance_Ohm[i][j]`` is the potential of electrode ``i`` for one
        ampere that electrode ``j`` leads into the soil.
    rho_Ohm_m : sequence of float, optional
        ``specific_earth_resistance`` of every bus for which the matrix
        holds. Defaults to the values the buses have in ``network``.
    description : str, optional
        A brief description.
    network : Network, optional
        The network to add the coupling to.

    Returns
    -------
    ElectrodeCoupling
        The new element.

    Raises
    ------
    ValueError
        If the matrix does not fit the buses or cannot be that of separate
        electrodes, if a bus is not in the network or belongs to another
        coupling, if the name is taken, or if neither ``rho_Ohm_m`` nor
        ``network`` is given.

    Examples
    --------
    >>> from groundinsight.api.examples import build_minimal
    >>> import groundinsight as gi
    >>> net = build_minimal()
    >>> coupling = gi.create_electrode_coupling(
    ...     name="b2 and b3", buses=["bus2", "bus3"], network=net,
    ...     resistance_Ohm=[[1.0, 0.2], [0.2, 1.0]])
    >>> coupling.rho_Ohm_m
    (100.0, 100.0)
    """
    if rho_Ohm_m is None:
        if network is None:
            raise ValueError("Without a network, rho_Ohm_m must say for which specific earth resistances the matrix holds.")
        missing = [bus for bus in buses if bus not in network.buses]
        if missing:
            raise ValueError(f"Electrode coupling '{name}': no bus {', '.join(map(repr, missing))} in network '{network.name}'.")
        rho_Ohm_m = [network.buses[bus].specific_earth_resistance for bus in buses]
    coupling = ElectrodeCoupling(
        name=name, description=description, buses=buses, resistance_Ohm=resistance_Ohm, rho_Ohm_m=rho_Ohm_m,
    )
    if network:
        network.add_electrode_coupling(coupling)
    return coupling


def create_low_impedance_neutral(
    name: str,
    bus: str,
    voltage_level: float,
    current: complex,
    remaining_capacitive_current: float = 0.0,
    harmonic_currents: Optional[Dict] = None,
    nominal_frequency: float = 50.0,
    description: Optional[str] = None,
    network: Optional[Network] = None,
) -> LowImpedanceNeutral:
    """
    Create a :class:`LowImpedanceNeutral` and optionally add it to a network.

    Parameters
    ----------
    name : str
        The name of the element.
    bus : str
        The bus at which the neutral is earthed.
    voltage_level : float
        Nominal line-to-line voltage of the system in kV.
    current : complex
        Current through the neutral in A at the nominal frequency for a fault
        at the busbar.
    remaining_capacitive_current : float, optional
        Capacitive earth-fault current in A of the part of the system that
        is not modelled. Defaults to 0.
    harmonic_currents : dict of float to complex, optional
        Current through the neutral in A at frequencies other than the
        nominal one. Defaults to none.
    nominal_frequency : float, optional
        Frequency of the system in Hz. Defaults to 50.
    description : str, optional
        A brief description.
    network : Network, optional
        The network to add the element to.

    Returns
    -------
    LowImpedanceNeutral
        The new element.

    Raises
    ------
    ValueError
        If the bus is not in the network, if the name is taken, or if a
        value is outside its range.

    Examples
    --------
    >>> import groundinsight as gi
    >>> neutral = gi.create_low_impedance_neutral(name="R", bus="UW", voltage_level=20.0, current=1000.0)
    >>> complex(neutral.current)
    (1000+0j)
    """
    neutral = LowImpedanceNeutral(
        name=name, description=description, bus=bus, voltage_level=voltage_level, current=current,
        remaining_capacitive_current=remaining_capacitive_current,
        harmonic_currents=harmonic_currents or {}, nominal_frequency=nominal_frequency,
    )
    if network:
        network.add_neutral(neutral)
    return neutral


def create_voltage_source(
    name: str,
    bus: str,
    voltage: Dict,
    source_impedance: Dict,
    description: Optional[str] = None,
    network: Optional[Network] = None,
) -> Source:
    """
    Create a Thevenin (voltage) source and optionally add it to a network.

    The Thevenin source models a frequency-dependent EMF ``voltage`` in
    series with a finite ``source_impedance``. In contrast to
    :func:`create_source`, which creates an ideal current source for
    stationary studies, this factory is intended for transient analyses
    where the fault current is determined by the loop impedance
    ``Z_src + Z_loop`` rather than being prescribed. The phase conductors
    are part of that loop: the branch types between the source and the fault
    need a ``phase_impedance_formula``, in a radial network as well.

    Parameters
    ----------
    name : str
        The name of the source.
    bus : str
        The name of the bus where the source is located.
    voltage : dict of float to ComplexNumber or complex
        Frequency-dependent EMF.
    source_impedance : dict of float to ComplexNumber or complex
        Frequency-dependent internal impedance. Must use the same
        frequency keys as ``voltage`` and must be non-zero.
    description : str, optional
        A brief description of the source. Defaults to ``None``.
    network : Network, optional
        The network to which the source should be added. Defaults to
        ``None``.

    Returns
    -------
    Source
        A newly created Thevenin source instance with
        ``source_type='voltage'``.

    Raises
    ------
    ValueError
        If the specified bus does not exist in the provided network, or
        if the input dictionaries do not satisfy the voltage-mode
        constraints.

    Examples
    --------
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> source = gi.create_voltage_source(
    ...     name="grid", bus="bus1",
    ...     voltage={50: 11547.0}, source_impedance={50: 0.5 + 2.0j},
    ...     network=net,
    ... )
    >>> source.source_type, sorted(net.sources)
    ('voltage', ['grid', 'src'])
    """
    if network and bus not in network.buses:
        raise ValueError(f"bus '{bus}' is not in the network '{network.name}'")

    source = Source(
        name=name,
        description=description,
        bus=bus,
        source_type="voltage",
        voltage=voltage,
        source_impedance=source_impedance,
    )
    if network:
        network.add_source(source)
    return source


def create_paths(network: Network):
    """
    Create all paths between the sources and the faults of the network.

    Identifies and maps each source to the ordered branch list of every
    simple path to each fault. The identified paths are added to the
    network's ``paths`` collection.

    Parameters
    ----------
    network : Network
        The network instance for which paths are to be defined.

    Raises
    ------
    ValueError
        If the network defines no sources or no faults. Path enumeration
        runs over ``sources x faults``, so an empty side yields no paths
        at all; every downstream step then succeeds on an unexcited
        system and reports 0 V at every bus. That is a plausible-looking
        result, not an error message, so it is rejected here instead.

    Notes
    -----
    The check is on *all* faults, not on ``active_fault``:
    :meth:`~groundinsight.models.core_models.Network.define_paths`
    enumerates every ``(source, fault)`` pair, and ``run_fault`` sets the
    active fault before it calls this function.

    Finding no path between an existing source and an existing fault is a
    different matter and stays permitted -- that is exactly what an
    outage scenario which islands the fault bus produces, and the
    all-zero result is then the correct answer.

    Examples
    --------
    Paths are what ``phase_current_mode="paths"`` reads:

    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> gi.create_paths(net)
    >>> [path.name for path in net.paths.values()]
    ['path_1']
    """
    _assert_network_is_excited(network)
    network.define_paths()


def require_source(network: Network) -> None:
    """
    Reject a network that has no source at all.

    Internal API: also used by :mod:`groundinsight.simulation.fault_sweep`;
    not exported from ``groundinsight`` and free to change in any release.

    Parameters
    ----------
    network : Network
        The network to check.

    Raises
    ------
    ValueError
        If the network defines neither a source nor an active neutral-point
        element.
    """
    if not network.sources and not any(neutral.active for neutral in network.neutrals.values()):
        raise ValueError(
            f"Network '{network.name}' defines no sources, so no source-to-fault "
            "path exists and the calculation would return 0 V at every bus. "
            "Add a source with gi.create_source(...) or gi.create_voltage_source(...)."
        )


def _assert_network_is_excited(network: Network) -> None:
    """
    Reject a network that has no source or no fault at all.

    Every downstream step succeeds on an unexcited system and reports 0 V
    at every bus -- a plausible-looking result rather than an error
    message. The check lives in its own helper because both
    :func:`create_paths` and :func:`run_fault` need it: ``run_fault`` does
    not enumerate paths in the default ``phase_current_mode="auto"``, so it
    cannot rely on the guard of ``create_paths``.

    Parameters
    ----------
    network : Network
        The network to check.

    Raises
    ------
    ValueError
        If the network defines no sources or no faults.

    Notes
    -----
    The check is on *all* faults, not on ``active_fault``. Finding no path
    between an existing source and an existing fault is a different matter
    and stays permitted -- that is exactly what an outage scenario which
    islands the fault bus produces, and the all-zero result is then the
    correct answer.
    """
    require_source(network)
    if not network.faults:
        raise ValueError(
            f"Network '{network.name}' defines no faults, so no source-to-fault "
            "path exists and the calculation would return 0 V at every bus. "
            "Add a fault with gi.create_fault(...)."
        )


def build_electrical_network(network: Network, auto_phase_currents: bool = False):
    """
    Build the electrical network and attach it to the :class:`Network` object.

    Initialises an :class:`ElectricalNetwork` helper based on the physical
    network's configuration and assigns it to the
    ``electrical_network`` attribute of the provided :class:`Network`
    instance. This step is invoked automatically by :func:`run_fault`.

    Parameters
    ----------
    network : Network
        The network instance for which the electrical network is to be
        built.
    auto_phase_currents : bool, optional
        If ``True``, the phase current through each branch comes from one
        solve of phase conductors, shields and electrodes together, which
        divides it over parallel routes. If ``False``, the phase current is
        derived from the enumerated source-to-fault paths using each
        branch's ``parallel_coefficient``. Defaults to ``False`` here;
        :func:`run_fault` passes ``True`` unless asked otherwise.

    Raises
    ------
    ImportError
        If the :class:`ElectricalNetwork` class cannot be imported.
    ValueError
        If a source that reaches the active fault has a value at none of the
        network frequencies. The checks of the input that
        :func:`run_fault` makes run here, while the vectors are assembled.

    Warns
    -----
    InputWarning
        ``SOURCE_FREQUENCY_GAP`` for a source that misses some network
        frequencies, ``SCALINGS_INCOMPLETE`` for an incomplete
        ``Fault.scalings``.
    ModelAssumptionWarning
        ``THEVENIN_COUPLING`` for a Thevenin source that drives coupled
        branches, with ``auto_phase_currents=False`` only.

    Examples
    --------
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> net.set_active_fault("fault")
    >>> gi.build_electrical_network(net)
    >>> net.electrical_network.bus_indices
    {'bus1': 0, 'bus2': 1, 'bus3': 2}
    """
    from groundinsight.electrical_network import ElectricalNetwork

    network.electrical_network = ElectricalNetwork(
        network, auto_phase_currents=auto_phase_currents, input_checks=True
    )


def _resolve_phase_current_mode(
    phase_current_mode: str, auto_parallel_coefficients: Optional[bool]
) -> bool:
    """
    Translate the mode arguments of :func:`run_fault` into one boolean.

    The deprecated ``auto_parallel_coefficients`` wins when it was passed
    explicitly, so existing call sites keep their exact behaviour even though
    the default of ``phase_current_mode`` is ``"auto"``.

    Parameters
    ----------
    phase_current_mode : str
        Either ``"auto"`` or ``"paths"``.
    auto_parallel_coefficients : bool or None
        Deprecated alias; ``None`` means it was not passed.

    Returns
    -------
    bool
        The value for ``ElectricalNetwork.auto_phase_currents``.

    Raises
    ------
    ValueError
        If ``phase_current_mode`` is neither ``"auto"`` nor ``"paths"``.
    """
    if phase_current_mode not in ("auto", "paths"):
        raise ValueError(
            f"phase_current_mode must be 'auto' or 'paths', got "
            f"{phase_current_mode!r}. 'auto' solves phase conductors, shields "
            f"and earth together and is the only mode that handles rings and "
            f"meshes; 'paths' is the deprecated pre-0.6 behaviour driven by "
            f"Branch.parallel_coefficient."
        )
    if auto_parallel_coefficients is not None:
        replacement = "auto" if auto_parallel_coefficients else "paths"
        message = (
            f"run_fault(auto_parallel_coefficients={auto_parallel_coefficients}) "
            f"is deprecated; pass phase_current_mode={replacement!r} instead. "
            "The old argument still wins when given, so this call is "
            "unaffected."
        )
        # Both channels on purpose. The logger line is what a user with
        # ``gi.set_log_level("WARNING")`` sees; the DeprecationWarning is what
        # ``pytest -W error::DeprecationWarning``, ``python -W error`` and
        # every linting/CI setup that watches for removals see -- and the
        # library default is a NullHandler, so the log line alone reaches
        # nobody who has not configured logging.
        warnings.warn(message, DeprecationWarning, stacklevel=warn_stacklevel(3))
        logger.warning("%s", message)
        return bool(auto_parallel_coefficients)
    if phase_current_mode == "paths":
        warnings.warn(
            "phase_current_mode='paths' is deprecated: the path-based phase "
            "split with Branch.parallel_coefficient is wrong for rings and "
            "meshes. phase_current_mode='auto' (the default) solves phase "
            "conductors, shields and earth together. The mode goes no earlier "
            "than two releases and six months after the release that "
            "deprecated it.",
            DeprecationWarning,
            stacklevel=warn_stacklevel(3),
        )
    return phase_current_mode == "auto"


def _warning_parallel_coeffcient(network: Network, parallel_coefficients: bool):
    """
    Warn when the legacy path-based mode meets a network with parallel routes.

    The check is scoped to the **active fault** and to a **single source**: only
    when one source reaches the active fault over two or more paths does the
    path-based scheme multiply the source current instead of splitting it.
    Counting paths across all faults would raise a false alarm on a strictly
    radial network that merely carries two fault definitions.

    Parameters
    ----------
    network : Network
        The network instance for which the warning is to be raised.
    parallel_coefficients : bool
        ``True`` when the automatic phase-network solve is active, in which case
        nothing is warned about.

    Warns
    -----
    ModelAssumptionWarning
        Code ``PARALLEL_COEFFICIENT_DEFAULT``, ``elements`` the sources that
        reach the active fault over more than one path. Collected into
        ``Result.diagnostics`` by :func:`run_fault`; a warning rather than a
        log line, because the library's default ``NullHandler`` would swallow
        a log line.

    Examples
    --------
        >>> import groundinsight as gi
        >>> network = gi.create_network(name="TestNetwork", frequencies=[50, 60], description="A test electrical network")
        >>> _warning_parallel_coeffcient(network=network, parallel_coefficients=False)
    """
    if parallel_coefficients:
        return

    active_fault = network.active_fault
    paths_per_source: Dict[str, int] = {}
    for path in network.paths.values():
        if active_fault is not None and path.fault != active_fault:
            continue
        paths_per_source[path.source] = paths_per_source.get(path.source, 0) + 1

    parallel_sources = [s for s, count in paths_per_source.items() if count > 1]
    if not parallel_sources:
        return

    # Only complain when the coefficients are still at their default, because a
    # user who set them deliberately has already made the call.
    default_coefficients = any(
        branch.parallel_coefficient is None or branch.parallel_coefficient == 1.0
        for path in network.paths.values()
        if active_fault is None or path.fault == active_fault
        for branch in path.segments
    )
    if not default_coefficients:
        return

    emit(
        ModelAssumptionWarning,
        f"Source(s) {', '.join(repr(s) for s in sorted(parallel_sources))} "
        f"reach fault '{active_fault}' over more than one path while "
        "parallel_coefficient is still 1.0 or None. In phase_current_mode="
        "'paths' every one of those paths carries the FULL source current, so "
        "the current is multiplied instead of split -- in a symmetric ring of "
        "two routes the coupled injections add up to (1 - 2k) I instead of "
        "(1 - k) I, which collapses the EPR to 0 for k = Z_m/Z_s = 0.5. Use "
        "the default phase_current_mode='auto', or set parallel_coefficient "
        "per branch.",
        code="PARALLEL_COEFFICIENT_DEFAULT",
        elements=[("source", s) for s in sorted(parallel_sources)],
        stacklevel=3,
    )


@renamed_parameters(fault_name="fault")
def run_fault(
    network: Network,
    fault: str,
    auto_parallel_coefficients: Optional[bool] = None,
    *,
    phase_current_mode: str = "auto",
):
    """
    Execute the fault calculation pipeline for a single fault.

    Sets the named fault as the active fault, builds the electrical
    network, solves the per-frequency nodal system, computes branch
    currents, reduction factors and grounding impedance. The results are
    stored on ``network.results[fault]``. :func:`groundinsight.solve` runs the
    same pipeline without writing anything into ``network``.

    Parameters
    ----------
    network : Network
        The network instance on which the fault calculations are to be
        performed.
    fault : str
        The name of the fault to activate and run calculations for. The
        former keyword ``fault_name`` is accepted as a deprecated alias.
    auto_parallel_coefficients : bool, optional
        Deprecated alias for ``phase_current_mode``. ``True`` maps to
        ``"auto"``, ``False`` to ``"paths"``. When given it wins over
        ``phase_current_mode`` so existing call sites keep their exact
        behaviour. Defaults to ``None`` (not given).
    phase_current_mode : {"auto", "paths"}, optional
        How the phase current per branch is determined.

        ``"auto"`` (default) solves phase conductors, shields and
        electrodes as one system per frequency: per branch the 2x2
        impedance matrix of shield and phase conductor (``Z_pp = Z_red +
        Z_m**2 / Z_s`` from the type's ``phase_impedance_formula``), the
        fault bonding the phase conductor to the earth of the fault bus,
        a Thevenin source in series with its ``source_impedance``. The
        split over rings, meshes and parallel branches follows from it --
        including what the shields carry -- and so does the loop current of
        a Thevenin source; ``Branch.parallel_coefficient`` is ignored. In a
        network without a mesh and without a Thevenin source the phase
        currents are the source currents, and nothing else is solved for
        them.

        ``"paths"``: every branch on any enumerated source-to-fault path
        receives the *full* source current scaled by its
        ``parallel_coefficient``. In a meshed network that multiplies the
        current instead of splitting it: in a symmetric ring of two routes,
        at the default coefficient of 1.0, the coupled injections add up to
        ``(1 - 2k) I`` instead of ``(1 - k) I`` (``k = Z_m / Z_s``). That
        collapses the EPR to 0 for ``k = 0.5`` and, where ``|1 - 2k| = 1``,
        reports it as if the shields did not couple at all. Deprecated
        (``DeprecationWarning``); kept for the deprecation period to
        reproduce studies made with this scheme.

    Returns
    -------
    Result
        The result of the run -- the same object that is stored as
        ``network.results[fault]``. Its ``diagnostics`` list holds every
        package warning raised during the run, with code and element
        references (see :mod:`groundinsight.diagnostics`).

    Raises
    ------
    ValueError
        If the specified fault does not exist in the network, if the
        network defines no sources or no faults at all, or if
        ``phase_current_mode`` is not one of the two accepted values.
    RuntimeError
        If there is an error during the network calculations.

    Warns
    -----
    ModelAssumptionWarning
        Among others (every package warning of the run is collected into
        ``Result.diagnostics``): ``ELECTRODES_CLOSE`` when the electrodes
        stand so close together that they influence each other through the
        soil, which the network leaves out -- if that changes ``Z_E`` by an
        estimated 5 % or more, from 2 % on it is recorded without a warning;
        ``PARALLEL_COEFFICIENT_DEFAULT`` when
        ``phase_current_mode="paths"`` meets a source that reaches the fault
        over several paths with default parallel coefficients.

    Notes
    -----
    ``"auto"`` does **not** enumerate the source-to-fault paths. It only
    needs to know which sources reach the fault, which
    :meth:`~groundinsight.models.core_models.Network.sources_reaching`
    answers with a breadth-first search over the active sub-graph. The
    enumeration is exponential in the number of independent loops -- a
    6x6 grid has 1 262 816 simple paths, about a minute of enumeration per
    ``run_fault`` while the solver itself needs milliseconds -- so it runs
    only in ``"paths"`` mode or when the user asks for it with
    :func:`create_paths`. ``network.paths`` is therefore normally empty
    after a default ``run_fault``; a path set that no longer matches the
    active topology is dropped so no later reader picks it up.

    Examples
    --------
    >>> import polars as pl
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> result = gi.run_fault(net, "fault")
    >>> result is net.results["fault"]
    True
    >>> epr = net.res_buses("fault").filter(pl.col("is_rms"))
    >>> [(row["bus_name"], round(row["EPR_V"], 2)) for row in epr.iter_rows(named=True)]
    [('bus1', 18.03), ('bus2', 0.0), ('bus3', 18.03)]
    """
    auto_phase_currents = _resolve_phase_current_mode(
        phase_current_mode, auto_parallel_coefficients
    )

    # Set the active fault
    network.set_active_fault(fault)

    # (Re)build paths when they are missing or the active topology changed
    # since they were last built (e.g. a manual Bus.active / Branch.active
    # flip or an in-place rewiring). Without this check run_fault would
    # silently reuse stale paths while the Y-matrix is rebuilt from the
    # current active flags, yielding a wrong EPR.
    #
    # Only the legacy ``phase_current_mode="paths"`` actually needs the
    # enumerated paths -- there they carry the phase current per branch.
    # ``"auto"`` (the default) solves a reduced phase-conductor network and
    # only needs to know *which* sources reach the fault, which
    # ``Network.sources_reaching`` answers with a breadth-first search. The
    # enumeration is exponential in the number of loops (1.26 million paths
    # and roughly a minute on a 6x6 grid, against milliseconds in the
    # solver), so it is not triggered in the default mode. Stale
    # paths are still dropped so that no later reader -- persistence, the
    # short-circuit aggregation -- picks up a path set that no longer
    # matches the topology. Users who want the
    # paths as data keep asking for them with ``gi.create_paths(network)``.
    _assert_network_is_excited(network)
    # Every package warning raised from here on belongs to this run. The
    # sink is per thread/task (see groundinsight.diagnostics), so concurrent
    # runs keep their messages apart, and it records warnings the caller has
    # filtered out as well -- the result carries them either way.
    with collecting() as sink:
        if not auto_phase_currents:
            if network.needs_path_rebuild():
                network.invalidate_paths()
                create_paths(network)
        elif network.paths and network.needs_path_rebuild():
            network.invalidate_paths()

        # Warn only in the legacy mode, and only when the network around this
        # fault actually has parallel routes -- see _warning_parallel_coeffcient.
        if not auto_phase_currents:
            _warning_parallel_coeffcient(network, auto_phase_currents)

        # Buses evaluated outside the grid of their earthing characteristic.
        report_extrapolation(network.buses, network.frequencies)

        # Build the electrical network from the physical network.
        # auto_phase_currents switches the phase-current determination from
        # the path-based scheme (parallel_coefficient per branch) to the
        # phase-network solve.
        build_electrical_network(network, auto_phase_currents=auto_phase_currents)

        # Solve the network
        network.electrical_network.solve_network()

        # Compute branch currents
        network.electrical_network.compute_branch_currents()

        # Compute reduction factors
        network.electrical_network.compute_reduction_factors()

        # Compute grounding impedance
        network.electrical_network.compute_grounding_impedance()

        # Electrodes so close that they influence each other through the soil.
        report_proximity(network.electrical_network)

    # Results are stored in net.results within the ElectricalNetwork methods;
    # the diagnostics of the run are attached to that same object.
    result = network.results[fault]
    result.diagnostics = unique(sink)
    # Stamp the inputs the result was computed from; Network.stale_results
    # compares the stamp with the network's inputs at any later time (GUI3).
    result.input_digest = network.input_digest(fault)
    return result


def create_network_assistant(
    name: str,
    frequencies: List,
    number_buses: int,
    bus_type: BusType,
    branch_type: BranchType,
    branch_length: List,
    specific_earth_resistance: float,
    description: Optional[str] = None,
) -> Network:
    """
    Create a linear network with a uniform bus and branch type.

    Initialises a :class:`Network` instance and populates it with
    ``number_buses`` buses and ``number_buses - 1`` branches connected
    sequentially to form a line topology. Impedance calculations are
    triggered upon adding buses and branches to the network.

    Parameters
    ----------
    name : str
        The name of the network.
    frequencies : list of float
        Frequencies (in Hz) at which network calculations are performed.
    number_buses : int
        The total number of buses to create.
    bus_type : BusType
        The type to assign to each bus.
    branch_type : BranchType
        The type to assign to each branch.
    branch_length : list of float
        Lengths of each branch connecting the buses. Must have
        ``number_buses - 1`` elements.
    specific_earth_resistance : float
        The specific earth resistance for all buses and branches
        (Ohm * m).
    description : str, optional
        A brief description of the network. Defaults to ``None``.

    Returns
    -------
    Network
        A fully initialised :class:`Network` instance with the specified
        configuration.

    Raises
    ------
    ValueError
        If ``number_buses`` is not an integer ``>= 1``, or if the length
        of ``branch_length`` does not match ``number_buses - 1``.

    Notes
    -----
    A line of ``n`` buses has ``n - 1`` branches, so ``branch_length``
    has one entry *fewer* than ``number_buses``. Passing ``n`` lengths --
    ``[1.0] * 30`` for ``number_buses=30``, read as "a 30 km line" -- is
    refused rather than truncated: dropping the surplus entry would return a
    network one span shorter than the one asked for, with no warning
    anywhere. Too few entries are refused the same way instead of failing
    with a bare ``IndexError`` from inside the loop.

    Examples
    --------
    >>> import groundinsight as gi
    >>> station = gi.BusType(name="station", system_type="Substation",
    ...                      voltage_level=20.0, impedance_formula="rho * 0.01")
    >>> cable = gi.BranchType(name="cable", grounding_conductor=True,
    ...                       self_impedance_formula="(0.25 + j * f * 0.012) * l",
    ...                       mutual_impedance_formula="j * f * 0.012 * l")
    >>> net = gi.create_network_assistant(
    ...     name="Linear5", frequencies=[50.0], number_buses=5, bus_type=station,
    ...     branch_type=cable, branch_length=[1.0] * 4, specific_earth_resistance=100.0)
    >>> list(net.buses), list(net.branches)
    (['bus1', 'bus2', 'bus3', 'bus4', 'bus5'], ['branch1', 'branch2', 'branch3', 'branch4'])
    """
    if isinstance(number_buses, bool) or not isinstance(number_buses, int):
        raise ValueError(
            f"number_buses must be an int >= 1, got "
            f"{number_buses!r} ({type(number_buses).__name__})."
        )
    if number_buses < 1:
        raise ValueError(f"number_buses must be >= 1, got {number_buses}.")

    try:
        n_lengths = len(branch_length)
    except TypeError:
        raise ValueError(
            f"branch_length must be a sequence of {number_buses - 1} lengths "
            f"(one per branch), got {branch_length!r} "
            f"({type(branch_length).__name__})."
        ) from None
    if n_lengths != number_buses - 1:
        raise ValueError(
            f"branch_length has {n_lengths} entries but a line of "
            f"{number_buses} buses has {number_buses - 1} branches. "
            "A line of n buses needs n-1 lengths."
        )

    net = create_network(name, frequencies, description)

    for i in range(number_buses):
        # create a bus with the name "bus"+i+1
        bus_name = f"bus{i+1}"
        create_bus(bus_name, bus_type, specific_earth_resistance, network=net)
        if i > 0:
            # create a branch with the name "branch"+i which connectes the buses from idx i-1 and i
            branch_name = f"branch{i}"
            create_branch(
                branch_name,
                branch_type,
                f"bus{i}",
                bus_name,
                branch_length[i - 1],
                specific_earth_resistance,
                network=net,
            )

    return net

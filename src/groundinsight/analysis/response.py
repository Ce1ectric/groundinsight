# analysis/response.py

r"""
Characterise a location in the network independently of the electrode there.

The idea this module implements: to describe what the network does *at* a given
station, remove the station's own electrode and ask what is left. Whatever
electrode is eventually installed there only ever appears as one shunt
admittance, so the network's contribution can be stated once and the electrode
varied afterwards -- including to its two extremes, an ideal electrode and none
at all.

That intuition turns out to be exact rather than approximate. Adding a shunt
``Y_B`` at bus ``b`` is a rank-one change to the system of the solve, so by the
Sherman-Morrison identity every nodal voltage is a **Möbius function** of it:

$$
\underline{u}(Y_B) = \underline{u}_0
    - \frac{Y_B\, \underline{z}\, u_{0,b}}{1 + Y_B Z_\text{net}}
$$

with three site-independent objects, all obtained without knowing the electrode:

``u_0``
    the nodal voltages of the fault solve with the electrode removed -- the
    **open-circuit response** of the location;
``z``
    the column ``Y_0^{-1} e_b`` of that system, i.e. the voltage everywhere per
    ampere injected at ``b``, source-free;
``Z_net = z_b``
    the driving-point impedance of everything *except* the local electrode --
    the parallel impedance the network offers at that point.

Two solves therefore determine the response for **every** electrode, exactly and
at no further cost. Measured against real solves at ``Z_B`` from 0.05 Ω to 500 Ω
and at a complex value, the closed form agrees to ``2e-15`` relative.

The system of the solve
-----------------------
What the electrode is a shunt *in* depends on what else follows it. With current
sources and no mesh in the phase conductors the phase currents are given, and
the system is the nodal matrix of the earthing network. The current of a voltage
source closes through the earthing network, and in a mesh of different cables
the shield currents act back on the division of the phase current: there the
phase currents follow the electrode, and the system is the coupled one of phase
conductors, shields and electrodes that ``run_fault`` solves. ``Z_net`` then
includes the way through phase conductors and sources, and the current of a
voltage source follows the electrode as the potentials do
(:meth:`BusResponse.fault_current`). The impedance of the earthing network alone
is :attr:`BusResponse.z_bus_open`.

The extremes
------------
``Z_B → ∞`` (no electrode) and ``Z_B → 0`` (ideal electrode) are the endpoints of
that curve and both are exact limits, not numerical stand-ins -- the ideal
electrode in particular, which the solver itself rejects because a zero impedance
is not a passive value it can invert.

The driving-point impedance is exactly ``Z_dp(Y_B) = 1/(Y_B + 1/Z_net)``. Whether
its magnitude falls as the electrode improves depends on the electrode's phase.
Along ``Y_B = t e^{j\varphi}`` with ``t`` growing,
``d|Y_B + 1/Z_net|^2/dt = 2t + 2\,Re(e^{j\varphi}\,\overline{1/Z_net})``, so
``|Z_dp|`` falls monotonically from ``|Z_net|`` to zero if and only if
``cos(\varphi - arg(1/Z_net)) >= 0``. A resistive electrode (real ``Y_B >= 0``)
always qualifies, because ``Re(1/Z_net) >= 0`` in a passive network, and so does
one in phase with ``1/Z_net``. A reactive electrode of the opposite sign to the
network's susceptance does not: it first *raises* ``|Z_dp|`` above ``|Z_net|``.
The largest magnitude over all passive electrodes is reached at
``Y_B = -j\,Im(1/Z_net)``, which cancels the network's susceptance and gives
``|Z_dp| = 1/Re(1/Z_net) = |Z_net|/cos(arg Z_net)``. That is 0.08 % above
``|Z_net|`` where the network seen from the bus is nearly resistive
(``arg Z_net`` = 2.2°) but 57 % at the far end of a four-bus cable chain
(``arg Z_net`` = 50°), so it is reported next to the two endpoints rather than
assumed to be negligible.

The reduction factor
--------------------
``ResultReductionFactor.value`` is ``r = |u_F| / (|Z_E| |I_F|)`` at the
**fault** bus. All three move with the electrode at ``bus`` -- ``u_F``, the
fault-bus driving point ``Z_E`` and the current of a voltage source are Möbius
in ``Y_B`` -- so ``r`` is evaluated per electrode
(:meth:`BusResponse.fault_driving_point`, :meth:`BusResponse.fault_current`).
When the bus being varied *is* the fault bus and the phase currents are given,
``r`` is the current into an ideal electrode there over ``I_F`` and does not
depend on the electrode at all: ``u_F = u_0 / (1 + Y_B Z_net)`` and
``Z_E = Z_net / (1 + Y_B Z_net)``, and the factor cancels. One voltage source
in a radial network changes nothing about that, because the electrode scales
all phase currents and ``I_F`` alike; in a mesh of different cables, or with
several voltage sources, it also shifts their division, and ``r`` moves with it.

The three cases are extremes of the **local** quantities only -- the potential
rise at the bus itself and its driving-point impedance. Quantities transferred
to *other* buses are not bounded by them: the EPR at a remote bus and the
reduction factor for a fault elsewhere can both exceed the ``ideal`` value for a
passive, purely capacitive ``Z_B``, because the phase of ``Y_B`` enters those
through a different combination than through ``1 + Y_B Z_net`` alone. Use
:meth:`BusResponse.sweep` -- which costs no solve -- when the worst case of a
transfer quantity is what a study needs.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence, Union

import numpy as np
import polars as pl
from pydantic import BaseModel, Field
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import splu

from groundinsight._electrodes import coupling_of
from groundinsight.electrical_network import restricted_columns
from groundinsight.models.core_models import Network
from groundinsight.utils.compat import renamed_parameters

logger = logging.getLogger(__name__)

__all__ = [
    "BusResponse",
    "bus_response",
]

#: Accepted spellings of an electrode in :meth:`BusResponse.evaluate`.
ElectrodeSpec = Union[complex, float, None]


class BusResponse(BaseModel):
    """
    Closed-form response of the network to the electrode at one bus.

    Built by :func:`bus_response`. Evaluating it costs no solve.

    Attributes
    ----------
    fault : str
        Fault the response was built for.
    bus : str
        Bus whose electrode is the free parameter.
    fault_bus : str
        Bus the fault sits on.
    frequencies : list of float
        Frequencies covered.
    bus_names : list of str
        The active buses of the network, in the order of the nodal system;
        the keys of the voltage dictionaries.
    z_network : dict of float to complex
        Driving-point impedance at ``bus`` with the local electrode removed --
        the parallel impedance the rest of the network offers at that location.
        Independent of anything installed at ``bus``. With a voltage source or
        a mesh of different cables the way through phase conductors and
        sources is part of it; :attr:`z_bus_open` is the earthing network
        alone.
    u_open : dict of float to dict of str to complex
        Nodal voltages with the local electrode removed.
    z_column : dict of float to dict of str to complex
        Voltage at every bus per ampere injected at ``bus``, source-free.
    r : dict of float to float or None
        The reduction factor of the **solved** fault, i.e. for the electrode
        that was installed at ``bus`` when :func:`bus_response` ran. The ``r``
        column of :meth:`evaluate` is evaluated for the electrode in hand; it
        is constant along the curve for ``bus == fault_bus`` unless the
        electrode shifts the division of the phase currents (see the module
        documentation).
    i_fault : dict of float to complex
        Fault current of the solved fault, the negated sum of source
        injections. :meth:`fault_current` gives it for any electrode.
    i_fault_open : dict of float to complex
        Fault current with the electrode at ``bus`` removed.
    i_fault_column : dict of float to complex
        Fault current per ampere injected at ``bus``, source-free. Zero
        without a voltage source.
    z_fault_open : dict of float to complex
        Driving-point impedance of the earthing network at the **fault** bus
        with the electrode at ``bus`` removed (Thevenin loop closures
        excluded) -- ``Z0_FF``.
    z_fault_transfer : dict of float to complex
        Transfer impedance between ``bus`` and the fault bus in that network
        -- ``Z0_Fb``.
    z_bus_open : dict of float to complex
        Driving-point impedance at ``bus`` in that network -- ``Z0_bb``; equal
        to :attr:`z_network` where the phase currents do not follow the
        electrode (no voltage source, no mesh of different cables).
    z_fault_ideal : dict of float to complex
        Where the electrode at ``bus`` is the only one of the fault side --
        no other electrode is connected to the fault bus through shields --
        the three open-network values above do not exist (that network
        floats). All of the fault current then leaves through the electrode
        at ``bus``, and ``Z_E = Z_B + z_fault_ideal`` with ``z_fault_ideal``
        the driving point at the fault bus for an ideal electrode at ``bus``.
        Present only at such frequencies.

    Examples
    --------
    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> _ = gi.run_fault(net, "fault")
    >>> response = gi.bus_response(net, fault="fault")
    >>> response.bus, round(abs(response.z_network[50.0]), 4)
    ('bus3', 1.0965)
    >>> frame = response.sweep([0.5, 1.0, 2.0])
    >>> [round(v, 2) for v in frame["EPR_V"]]
    [11.73, 18.03, 24.28]
    """

    model_config = {"arbitrary_types_allowed": True}

    fault: str
    bus: str
    fault_bus: str
    frequencies: List[float]
    bus_names: List[str]
    z_network: Dict[float, complex]
    u_open: Dict[float, Dict[str, complex]]
    z_column: Dict[float, Dict[str, complex]]
    r: Dict[float, Optional[float]] = Field(default_factory=dict)
    i_fault: Dict[float, complex] = Field(default_factory=dict)
    i_fault_open: Dict[float, complex] = Field(default_factory=dict)
    i_fault_column: Dict[float, complex] = Field(default_factory=dict)
    z_fault_open: Dict[float, complex] = Field(default_factory=dict)
    z_fault_transfer: Dict[float, complex] = Field(default_factory=dict)
    z_bus_open: Dict[float, complex] = Field(default_factory=dict)
    z_fault_ideal: Dict[float, complex] = Field(default_factory=dict)

    # -- the curve ------------------------------------------------------------

    def admittance(self, z_bus: ElectrodeSpec) -> complex:
        """
        Translate an electrode spelling into a shunt admittance.

        ``None`` and an infinite impedance both mean *no electrode*
        (``Y_B = 0``); a zero impedance means an *ideal* one and is returned as
        ``inf``, which :meth:`voltages` handles as a limit rather than a
        division.

        Parameters
        ----------
        z_bus : complex, float or None
            The electrode impedance in ohms; ``None`` for no electrode.

        Returns
        -------
        complex
            The shunt admittance ``Y_B = 1 / z_bus`` in siemens: ``0`` without
            an electrode, ``inf`` for an ideal one.

        Notes
        -----
        The electrode is a value, not a frequency-dependent model: the
        frequency dependence lives in :attr:`z_network` and in whatever the
        caller passes per frequency. The method therefore takes no frequency:
        a parameter it never read would promise an influence it does not
        have.
        """
        if z_bus is None:
            return 0.0 + 0.0j
        z = complex(z_bus)
        if np.isinf(z.real) or np.isinf(z.imag):
            return 0.0 + 0.0j
        if z == 0:
            return complex(np.inf, 0.0)
        return 1.0 / z

    def _electrode_current(self, z_bus: ElectrodeSpec, freq: float) -> complex:
        """
        Current into the soil through the electrode at ``bus``.

        ``I_B = Y_B u_0b / (1 + Y_B Z_net)``, for an ideal electrode its limit
        ``u_0b / Z_net``. By superposition everything the electrode changes
        follows from this one current: the potentials are ``u_0 - z I_B``, the
        fault current is ``I_F0 - i_F I_B``.
        """
        u0_b = self.u_open[freq][self.bus]
        z_net = self.z_network[freq]
        y = self.admittance(z_bus)
        if np.isinf(y.real):
            # Ideal electrode: the Y_B -> inf limit of the Möbius form. A
            # network that holds the bus at remote earth by itself leaves it
            # nothing to take.
            return u0_b / z_net if z_net != 0 else 0.0 + 0.0j
        denominator = 1.0 + y * z_net
        if denominator == 0:
            # A reactive electrode exactly at the network's own pole. Physically
            # unreachable with a passive electrode (it needs Re(Y_B) < 0), but
            # named rather than returned as inf.
            raise ValueError(
                f"The electrode {z_bus!r} at bus '{self.bus}' cancels the "
                f"network admittance exactly at {freq} Hz (1 + Y_B*Z_net = 0), "
                f"so the response has a pole there. That requires a negative "
                f"conductance, which no passive electrode has."
            )
        return y * u0_b / denominator

    @renamed_parameters(freq="frequency")
    def voltages(
        self, z_bus: ElectrodeSpec, frequency: float
    ) -> Dict[str, complex]:
        """
        Nodal voltages for one electrode at one frequency.

        Both endpoints are evaluated as limits, so an ideal electrode gives
        exactly zero at ``bus`` instead of a very small number.

        Parameters
        ----------
        z_bus : complex, float or None
            The electrode at ``bus`` in Ohm: ``None`` or an infinite value
            for no electrode, ``0`` for an ideal one (see :meth:`admittance`).
        frequency : float
            One of the frequencies of the response, in Hz. The former
            keyword ``freq`` is accepted as a deprecated alias.

        Returns
        -------
        dict of str to complex
            The EPR phasor per bus.
        """
        u0 = self.u_open[frequency]
        z_col = self.z_column[frequency]
        i_b = self._electrode_current(z_bus, frequency)
        return {name: u0[name] - z_col[name] * i_b for name in self.bus_names}

    @renamed_parameters(freq="frequency")
    def driving_point(self, z_bus: ElectrodeSpec, frequency: float) -> complex:
        """
        ``Z_dp = 1 / (Y_B + 1/Z_net)`` -- the impedance seen at ``bus``.

        Parameters
        ----------
        z_bus : complex, float or None
            The electrode at ``bus`` in Ohm: ``None`` or an infinite value
            for no electrode, ``0`` for an ideal one (see :meth:`admittance`).
        frequency : float
            One of the frequencies of the response, in Hz. The former
            keyword ``freq`` is accepted as a deprecated alias.

        Returns
        -------
        complex
            The driving-point impedance in Ohm.
        """
        y = self.admittance(z_bus)
        if np.isinf(y.real):
            return 0.0 + 0.0j
        z_net = self.z_network[frequency]
        if z_net == 0:
            return 0.0 + 0.0j
        total = y + 1.0 / z_net
        if total == 0:
            return complex(np.inf, 0.0)
        return 1.0 / total

    def fault_current(self, z_bus: ElectrodeSpec, frequency: float) -> complex:
        """
        ``I_F``, the fault current for one electrode at ``bus``.

        A current source drives the same current whatever the electrode. The
        current of a voltage source closes through the earthing network and
        follows the electrode as the potentials do:
        ``I_F(Y_B) = I_F0 - i_F I_B`` with ``I_F0`` (:attr:`i_fault_open`) the
        fault current without the electrode, ``i_F`` (:attr:`i_fault_column`)
        the one per ampere injected at ``bus`` and ``I_B`` the current through
        the electrode.

        Parameters
        ----------
        z_bus : complex, float or None
            The electrode at ``bus``, as for :meth:`evaluate`.
        frequency : float
            Frequency in Hz.

        Returns
        -------
        complex
            The fault current in ampere, with the sign of :attr:`i_fault`.
        """
        i_b = self._electrode_current(z_bus, frequency)
        return self.i_fault_open[frequency] - self.i_fault_column[frequency] * i_b

    def fault_driving_point(
        self, z_bus: ElectrodeSpec, frequency: float
    ) -> Optional[complex]:
        """
        ``Z_E``, the driving-point impedance at the fault bus, for one electrode.

        The electrode sits at ``bus``; the impedance is the one seen at the
        **fault** bus.

        The shunt ``Y_B`` at ``bus`` is a rank-one change of the earthing
        network, so the fault-bus driving point is Möbius in it as well:

        ``Z_FF(Y_B) = Z0_FF - Y_B * Z0_Fb**2 / (1 + Y_B * Z0_bb)``

        with both endpoints as exact limits. It is the quantity
        ``run_fault`` reports as ``ResultReductionFactor.z_earthing`` and as
        the grounding impedance; for ``bus == fault_bus`` it equals
        :meth:`driving_point` where the phase currents do not follow the
        electrode (no voltage source, no mesh of different cables).

        Where the electrode at ``bus`` is the only one of the fault side
        (:attr:`z_fault_ideal`), every ampere leaves through it and
        ``Z_FF = Z_B + z_fault_ideal``: finite for every electrode, undefined
        without one.

        Parameters
        ----------
        z_bus : complex, float or None
            The electrode at ``bus``, as for :meth:`evaluate`.
        frequency : float
            Frequency in Hz.

        Returns
        -------
        complex or None
            ``None`` where ``Z_E`` does not exist: the fault side reaches
            remote earth only through the loop closure of a voltage source --
            whatever the electrode at ``bus``, or because ``z_bus`` is ``None``
            and the electrode at ``bus`` was its only path.
        """
        z_ff = self.z_fault_open.get(frequency)
        z_fb = self.z_fault_transfer.get(frequency)
        z_bb = self.z_bus_open.get(frequency)
        if z_ff is None or z_fb is None or z_bb is None:
            ideal = self.z_fault_ideal.get(frequency)
            if ideal is None:
                return None
            y = self.admittance(z_bus)
            if y == 0:
                return None
            if np.isinf(y.real):
                return ideal
            return ideal + 1.0 / y
        if z_fb == 0:
            # No shield joins ``bus`` to the fault side: its electrode does
            # not act there, and ``z_bb`` is infinite where it is the only
            # one of its own group.
            return z_ff
        y = self.admittance(z_bus)
        if np.isinf(y.real):
            return z_ff - z_fb * z_fb / z_bb
        if y == 0:
            return z_ff
        denominator = 1.0 + y * z_bb
        if denominator == 0:
            return None
        return z_ff - y * z_fb * z_fb / denominator

    @renamed_parameters(freq="frequency")
    def worst_case_electrode(self, frequency: float) -> Dict[str, complex]:
        """
        The passive electrode that maximises ``|Z_dp|``, and the value it gives.

        Over the closed right half-plane of ``Y_B`` the magnitude of
        ``1/(Y_B + Y_net)`` is largest where the imaginary parts cancel and the
        real part is as small as it can be, i.e. at ``Y_B = -j*Im(Y_net)``. The
        result exceeds ``|Z_net|`` only slightly in a cable network, but it is
        the true bound rather than an assumed one.

        Parameters
        ----------
        frequency : float
            One of the frequencies of the response, in Hz. The former
            keyword ``freq`` is accepted as a deprecated alias.

        Returns
        -------
        dict
            ``z_bus`` (the electrode, purely reactive) and ``z_driving_point``.

        Raises
        ------
        ValueError
            If ``Re(1/Z_net) <= 0``. The bound ``1/Re(Y_net)`` is only the
            maximum while the network's conductance is positive; a
            non-positive one turns the same expression into a negative or
            infinite "worst case" that reads like an answer.
        """
        z_net = self.z_network[frequency]
        if z_net == 0 or not np.isfinite(z_net):
            return {"z_bus": complex(np.inf, 0.0), "z_driving_point": z_net}
        y_net = 1.0 / z_net
        if y_net.real <= 0:
            raise ValueError(
                f"The network at bus '{self.bus}' has a non-positive "
                f"conductance at {frequency} Hz (Re(1/Z_net) = {y_net.real:g}), so "
                f"the passive worst case 1/Re(Y_net) is not a maximum -- it "
                f"would come back negative or infinite. A passive network "
                f"cannot do this: check the grounding impedances of network "
                f"'{self.fault}' behind this bus, and whether the assembled "
                f"system still matches them (see run_fault)."
            )
        y_b = complex(0.0, -y_net.imag)
        if y_b == 0:
            return {"z_bus": complex(np.inf, 0.0), "z_driving_point": z_net}
        return {"z_bus": 1.0 / y_b, "z_driving_point": 1.0 / y_net.real}

    # -- derived engineering quantities ---------------------------------------

    def _reduction_factor(self, z_bus: ElectrodeSpec, freq: float) -> Optional[float]:
        """
        ``r = |I_E| / |I_F|`` with ``I_E = u_F / Z_E`` at the **fault** bus.

        The definition of ``ResultReductionFactor.value``, with ``u_F`` the
        potential, ``Z_E`` (:meth:`fault_driving_point`) and ``I_F``
        (:meth:`fault_current`) for the electrode in hand. At the fault bus
        itself ``I_E`` is the current through the electrode plus what leaves
        through everything else, ``u_F / Z0_FF``: the same number, and it has a
        value for the ideal electrode, where ``u_F`` and ``Z_E`` are both zero.

        Parameters
        ----------
        z_bus : complex, float or None
            The electrode at ``bus``.
        freq : float
            Frequency in Hz.

        Returns
        -------
        float or None
            ``None`` where ``Z_E`` is undefined or the frequency carries no
            fault current.
        """
        z_e = self.fault_driving_point(z_bus, freq)
        if z_e is None or not np.isfinite(z_e):
            return None
        i_fault = self.fault_current(z_bus, freq)
        if i_fault == 0:
            return None
        i_b = self._electrode_current(z_bus, freq)
        u_f = self.u_open[freq][self.fault_bus] - self.z_column[freq][self.fault_bus] * i_b
        if self.bus != self.fault_bus:
            return float(abs(u_f / z_e) / abs(i_fault)) if z_e != 0 else None
        z_rest = self.z_fault_open.get(freq)
        i_earth = i_b if z_rest is None else i_b + u_f / z_rest
        return float(abs(i_earth) / abs(i_fault))

    def evaluate(
        self, z_bus: ElectrodeSpec, *, label: Optional[str] = None
    ) -> pl.DataFrame:
        """
        Everything the location does for one electrode, as one frame.

        Parameters
        ----------
        z_bus : complex, float or None
            The electrode. ``None`` or an infinite value means *none installed*,
            ``0`` means *ideal*. Both are evaluated as exact limits.
        label : str, optional
            Value of the ``case`` column. Defaults to a readable rendering of
            ``z_bus``.

        Returns
        -------
        pl.DataFrame
            One row per frequency: ``case``, ``bus``, ``fault``,
            ``frequency_Hz``, ``Z_bus_Ohm``, ``Z_network_Ohm``,
            ``Z_driving_point_Ohm``, ``EPR_V``, ``EPR_deg``, ``I_electrode_A``,
            ``r``, ``Z_G_Ohm``, plus ``EPR_<bus>_V`` for every other bus.

        Notes
        -----
        ``r`` is evaluated **for this electrode** at the fault bus; the module
        documentation says when it is constant across the electrodes of the
        fault bus. ``Z_G_Ohm`` is the EN 50522 earthing impedance
        ``|Z_E|``: the driving-point impedance of the earthing network at the
        **fault** bus for this electrode (:meth:`fault_driving_point`), the same
        definition :func:`~groundinsight.network_operations.run_fault` reports.
        For ``bus == fault_bus`` it equals ``Z_driving_point_Ohm`` in a network
        without voltage source and without a mesh of different cables.
        """
        return _frame(self._rows(z_bus, label, self.frequencies))

    def _rows(
        self,
        z_bus: ElectrodeSpec,
        label: Optional[str],
        frequencies: Sequence[float],
    ) -> List[Dict[str, object]]:
        """
        The rows :meth:`evaluate` builds, for a chosen subset of frequencies.

        Split out so :meth:`extremes` can ask for the one frequency whose worst
        case it is evaluating instead of building every frequency and throwing
        all but one row away -- which made that method quadratic in the number
        of frequencies (126 ms at 20 frequencies against 3 ms at one).
        """
        rows: List[Dict[str, object]] = []
        for freq in frequencies:
            u = self.voltages(z_bus, freq)
            z_dp = self.driving_point(z_bus, freq)
            u_b = u[self.bus]
            r = self._reduction_factor(z_bus, freq)
            z_g = self.fault_driving_point(z_bus, freq)
            row = {
                "case": label if label is not None else _render(z_bus),
                "fault": self.fault,
                "bus": self.bus,
                "frequency_Hz": float(freq),
                "Z_bus_Ohm": _magnitude(z_bus),
                "Z_network_Ohm": float(abs(self.z_network[freq])),
                "Z_driving_point_Ohm": float(abs(z_dp)),
                "EPR_V": float(abs(u_b)),
                "EPR_deg": float(np.degrees(np.angle(u_b))),
                "I_electrode_A": float(abs(self._electrode_current(z_bus, freq))),
                "r": r,
                "Z_G_Ohm": None if z_g is None else float(abs(z_g)),
            }
            for name in self.bus_names:
                if name != self.bus:
                    row[f"EPR_{name}_V"] = float(abs(u[name]))
            rows.append(row)
        return rows

    def extremes(self) -> pl.DataFrame:
        """
        The bracket: no electrode, ideal electrode, and the passive worst case.

        Three rows per frequency, labelled ``"open"``, ``"ideal"`` and
        ``"worst_passive"``. The first two are the endpoints of the curve; the
        third is the reactive electrode that maximises the driving-point
        magnitude (see :meth:`worst_case_electrode`).

        Returns
        -------
        pl.DataFrame
            The rows of :meth:`evaluate` for the three cases, stacked.
        """
        frames = [
            self.evaluate(None, label="open"),
            self.evaluate(0.0, label="ideal"),
        ]
        worst_rows: List[Dict[str, object]] = []
        for freq in self.frequencies:
            worst = self.worst_case_electrode(freq)
            worst_rows.extend(self._rows(worst["z_bus"], "worst_passive", [freq]))
        frames.append(_frame(worst_rows))
        return pl.concat(frames, how="diagonal")

    def sweep(
        self,
        z_values: Sequence[ElectrodeSpec],
        *,
        labels: Optional[Sequence[str]] = None,
    ) -> pl.DataFrame:
        """
        Evaluate many electrodes at once. No solve, whatever the length.

        Parameters
        ----------
        z_values : sequence
            Electrodes, in the spellings :meth:`evaluate` accepts.
        labels : sequence of str, optional
            One label per value. Defaults to a rendering of each value.

        Returns
        -------
        pl.DataFrame
            The rows of :meth:`evaluate` for every electrode, stacked in the
            order of ``z_values``.

        Raises
        ------
        ValueError
            If ``z_values`` is empty, or if ``labels`` has a different length.
            An empty sweep would otherwise reach ``pl.concat([])`` and come
            back as a polars error about an empty iterable, which names
            neither the argument nor the caller's mistake.
        """
        if not len(z_values):
            raise ValueError(
                "sweep() needs at least one electrode; an empty z_values has "
                "no frame to build. Pass the electrodes to evaluate, e.g. "
                "sweep([1.0, 10.0, None])."
            )
        if labels is not None and len(labels) != len(z_values):
            raise ValueError(
                f"{len(z_values)} electrode(s) were given but {len(labels)} "
                f"label(s); they have to correspond one to one."
            )
        frames = [
            self.evaluate(z, label=None if labels is None else labels[i])
            for i, z in enumerate(z_values)
        ]
        return pl.concat(frames, how="diagonal")

    def __str__(self):
        return (
            f"BusResponse(bus={self.bus}, fault={self.fault}, "
            f"frequencies={self.frequencies})"
        )


def _frame(rows: List[Dict[str, object]]) -> pl.DataFrame:
    """
    Build the evaluation frame with the nullable columns pinned to ``Float64``.

    Columns that are legitimately all-null for one case ("open" has no finite
    electrode impedance) would otherwise come out as ``Null`` dtype and refuse
    to stack with the other cases.
    """
    nullable = ["Z_bus_Ohm", "r", "Z_G_Ohm"]
    return pl.DataFrame(rows).with_columns(
        [pl.col(name).cast(pl.Float64) for name in nullable]
    )


def _render(z_bus: ElectrodeSpec) -> str:
    """Readable label for an electrode."""
    if z_bus is None:
        return "open"
    z = complex(z_bus)
    if np.isinf(z.real) or np.isinf(z.imag):
        return "open"
    if z == 0:
        return "ideal"
    if z.imag == 0:
        return f"{z.real:g} Ohm"
    return f"{z.real:g}{z.imag:+g}j Ohm"


def _magnitude(z_bus: ElectrodeSpec) -> Optional[float]:
    """Magnitude of an electrode for the frame, ``None`` where it is infinite."""
    if z_bus is None:
        return None
    z = complex(z_bus)
    if np.isinf(z.real) or np.isinf(z.imag):
        return None
    return float(abs(z))


def _subtract_from_diagonal(matrix: csc_matrix, k: int, value: complex) -> csc_matrix:
    """``matrix[k, k] -= value`` on a CSC matrix, in place where the entry exists.

    Item assignment on a CSC matrix goes through SciPy's general indexing
    machinery and warns when it changes the structure; the diagonal entry of
    a bus with an electrode always exists, so the value is subtracted on the
    data array directly.

    Parameters
    ----------
    matrix : scipy.sparse.csc_matrix
        The matrix to modify (a copy owned by the caller).
    k : int
        Row and column of the entry.
    value : complex
        The value to subtract.

    Returns
    -------
    scipy.sparse.csc_matrix
        The modified matrix (the same object unless the entry was absent).
    """
    start, stop = matrix.indptr[k], matrix.indptr[k + 1]
    hits = np.flatnonzero(matrix.indices[start:stop] == k)
    if hits.size:
        matrix.data[start + hits[0]] -= value
        return matrix
    correction = csc_matrix(
        (np.array([value], dtype=complex), (np.array([k]), np.array([k]))),
        shape=matrix.shape,
    )
    return (matrix - correction).tocsc()


def bus_response(
    network: Network,
    *,
    fault: str,
    bus: Optional[str] = None,
) -> BusResponse:
    """
    Build the closed-form response of the network to the electrode at one bus.

    Requires a solved fault: the system ``run_fault`` assembled is reused, the
    bus's own shunt is taken back out of it, and two right-hand sides are solved
    against the one factorisation -- the fault with the electrode removed and a
    unit injection at the bus. Neither depends on the electrode, which is why
    the result covers every electrode. The unit columns of the earthing network
    alone give ``Z_E``.

    Parameters
    ----------
    network : Network
        A network with ``network.results[fault]`` present, i.e. after
        :func:`~groundinsight.network_operations.run_fault`.
    fault : str
        The solved fault.
    bus : str, optional
        Bus whose electrode is the free parameter. Defaults to the fault bus.

    Returns
    -------
    BusResponse
        The response of the network to the electrode at ``bus``; evaluating
        it for any electrode costs no further solve.

    Raises
    ------
    ValueError
        If the fault has not been solved, if the bus is unknown or inactive, if
        its electrode is influenced by others through the soil
        (:class:`~groundinsight.ElectrodeCoupling`), or
        if the network without that electrode has no path to reference earth --
        in which case there is nothing to characterise, because the location's
        behaviour *is* its own electrode.

    Examples
    --------
    The fault bus of the minimal network, with its own electrode as the free
    parameter -- every electrode is evaluated without another solve:

    >>> import groundinsight as gi
    >>> from groundinsight.api.examples import build_minimal
    >>> net = build_minimal()
    >>> _ = gi.run_fault(net, "fault")
    >>> response = gi.bus_response(net, fault="fault", bus="bus3")
    >>> row = response.evaluate(1.0)
    >>> round(row["EPR_V"].item(), 2)
    18.03
    """
    if fault not in network.results:
        raise ValueError(
            f"Fault '{fault}' has no result on network '{network.name}'. The "
            f"response is read off the assembled nodal system, so call "
            f"run_fault first."
        )
    electrical = network.electrical_network
    if electrical is None or not getattr(electrical, "Y_sparse", None):
        raise ValueError(
            f"Network '{network.name}' carries no assembled electrical network. "
            f"Call run_fault before asking for a bus response."
        )
    # The response is read off the assembled matrices, and those are a
    # snapshot: an impedance changed after ``run_fault`` -- by hand, or by a
    # study that scaled rho and put it back -- does not reach them. Reading a
    # stale Y next to the current impedances does not fail loudly; it produced
    # a *negative* driving-point impedance in the review case, because the
    # shunt taken out below was never the shunt that went in. So refuse rather
    # than answer.
    if not electrical.matches_network_state():
        raise ValueError(
            f"The assembled nodal system of network '{network.name}' was built "
            f"from different model values than the ones the network carries "
            f"now (impedances, active flags or the active fault changed since "
            f"the last run_fault). A bus response read off it would mix the two "
            f"states and can come out non-physical -- a negative driving-point "
            f"impedance, for instance. Call run_fault again for fault "
            f"'{fault}' before asking for the response."
        )

    target = bus if bus is not None else network.faults[fault].bus
    if target not in electrical.bus_indices:
        known = sorted(electrical.bus_indices)
        raise ValueError(
            f"Bus '{target}' is not part of the solved system of network "
            f"'{network.name}'. Active buses: {known}."
        )

    coupling = coupling_of(network, target)
    if coupling is not None:
        raise ValueError(
            f"Bus '{target}' belongs to the electrode coupling '{coupling}': its electrode and its neighbours "
            f"influence each other through the soil, so it is not one shunt that could be exchanged in a closed "
            f"form. Change the earthing impedance of the bus and call run_fault again for each electrode."
        )

    index = electrical.bus_indices
    order = sorted(index, key=lambda name: index[name])
    k = index[target]
    frequencies = [float(f) for f in network.frequencies]

    result = network.results[fault]
    reduction = result.reduction_factor
    r = dict(reduction.value) if reduction is not None else {}

    z_network: Dict[float, complex] = {}
    u_open: Dict[float, Dict[str, complex]] = {}
    z_column: Dict[float, Dict[str, complex]] = {}
    i_fault: Dict[float, complex] = {}
    i_fault_open: Dict[float, complex] = {}
    i_fault_column: Dict[float, complex] = {}
    z_fault_open: Dict[float, complex] = {}
    z_fault_transfer: Dict[float, complex] = {}
    z_bus_open: Dict[float, complex] = {}
    z_fault_ideal: Dict[float, complex] = {}
    fault_bus = network.faults[fault].bus

    for freq in frequencies:
        Y = electrical.Y_sparse.get(freq)
        i_vector = electrical.i_vectors.get(freq)
        if Y is None or i_vector is None:
            continue

        # The resolved grounding impedance of every bus, and the admittance the
        # assembly stamped for it, in one call. The same values answer three
        # questions below -- the shunt to remove, whether any other bus
        # reaches earth, and the electrode currents.
        impedances, admittances = electrical.grounding_shunts(freq)
        electrode = np.isfinite(impedances) & (impedances != 0)

        # Take the bus's own shunt back out of a copy of the sparse matrix.
        # The same rules as the assembly: a missing or infinite impedance
        # never contributed one in the first place. The value subtracted is
        # the one that was added, so an electrode that was the bus's only
        # connection leaves an exact zero behind.
        Y0 = Y.copy()
        if electrode[k]:
            Y0 = _subtract_from_diagonal(Y0, k, admittances[k])

        # The check is structural, not a tolerance: at least one *other* bus of
        # the target's group -- the buses joined to it through shields or a
        # voltage source's loop closure -- has to carry a finite, non-zero
        # grounding impedance once the target's shunt is gone. Leaving it to
        # the linear solver is not enough -- measured on the exactly singular
        # case, numpy returns a finite but meaningless -2.25e15 instead of
        # raising, the same inconsistency the DC work found in scipy's splu --
        # and an earthed bus elsewhere in the network does not help a group
        # that is not connected to it.
        others = electrode.copy()
        others[k] = False
        labels = electrical.bus_groups(freq, Y0)
        if not np.any(others & (labels == labels[k])):
            raise ValueError(
                f"With the electrode at bus '{target}' removed, no other bus of "
                f"network '{network.name}' connected to it has a finite "
                f"grounding impedance at {freq} Hz, so there is no path to "
                f"reference earth. There is nothing to characterise "
                f"independently of that electrode: at this location the "
                f"network's behaviour *is* the electrode. Pick a bus that has "
                f"at least one other earthed bus behind it."
            )

        # The factorisation is a sparse LU of the assembled matrix: a dense
        # solve on a copy of a dense ``Y`` is cubic in the number of buses --
        # 5.6 s on a 2000-bus ring at seven frequencies, the dense earthing
        # columns included.
        try:
            factor = splu(Y0)
            solved, source_currents = _open_solutions(electrical, factor, k, freq)
        except (np.linalg.LinAlgError, RuntimeError) as exc:
            raise ValueError(
                f"The nodal system of network '{network.name}' is singular at "
                f"{freq} Hz once the electrode at bus '{target}' is removed, "
                f"even though other buses are earthed. Check for a subnetwork "
                f"that reaches earth only through '{target}'."
            ) from exc
        if not np.all(np.isfinite(solved)):
            raise ValueError(
                f"The response of bus '{target}' at {freq} Hz came out "
                f"non-finite. That points at an infinite or NaN impedance "
                f"somewhere in network '{network.name}' rather than at the bus "
                f"itself."
            )

        z_network[freq] = complex(solved[k, 1])
        u_open[freq] = dict(zip(order, solved[:, 0].tolist(), strict=True))
        z_column[freq] = dict(zip(order, solved[:, 1].tolist(), strict=True))
        # The reported fault current is the negated sum of the source currents.
        i_fault[freq] = -complex(electrical.total_source_currents[freq])
        i_fault_open[freq], i_fault_column[freq] = (-source_currents).tolist()

        # The earthing network without the electrode at ``target`` and without
        # the Thevenin loop closures: three numbers make the fault-bus driving
        # point Z_E available for every electrode (fault_driving_point, F4).
        earth_columns = _earthing_columns(
            electrical, Y0, factor, k, index[fault_bus], freq
        )
        if earth_columns is not None:
            kind, values = earth_columns
            if kind == "open":
                z_fault_open[freq], z_fault_transfer[freq], z_bus_open[freq] = values
            else:
                z_fault_ideal[freq] = values

    if not z_network:
        raise ValueError(
            f"No frequency of fault '{fault}' carried an assembled system, so "
            f"there is no response to build."
        )

    return BusResponse(
        fault=fault,
        bus=target,
        fault_bus=network.faults[fault].bus,
        frequencies=[f for f in frequencies if f in z_network],
        bus_names=order,
        z_network=z_network,
        u_open=u_open,
        z_column=z_column,
        r=r,
        i_fault=i_fault,
        i_fault_open=i_fault_open,
        i_fault_column=i_fault_column,
        z_fault_open=z_fault_open,
        z_fault_transfer=z_fault_transfer,
        z_bus_open=z_bus_open,
        z_fault_ideal=z_fault_ideal,
    )


def _open_solutions(electrical, factor, bus_idx: int, freq: float):
    """
    The fault and one ampere at a bus, both solved without the electrode there.

    The electrode is one shunt in the system these are solutions of, and that
    has to be the system in which everything that follows the electrode is an
    unknown. Where the phase currents do -- a voltage source feeds the
    fault, or the phase conductors form a mesh -- it is the coupled system of
    phase conductors, shields and electrodes ``run_fault`` solved
    (:meth:`~groundinsight.electrical_network.ElectricalNetwork.coupled_open_response`).
    Everywhere else the phase currents are given, and the nodal system of the
    earthing network with their induced currents as injection is enough.

    Parameters
    ----------
    electrical : ElectricalNetwork
        The solved system.
    factor : scipy.sparse.linalg.SuperLU
        Factorisation of its nodal matrix without the electrode at
        ``bus_idx``.
    bus_idx : int
        Row of the bus.
    freq : float
        Frequency in Hz.

    Returns
    -------
    potentials : numpy.ndarray
        ``(buses, 2)``: column 0 for the fault, column 1 for one ampere
        injected at the bus, source-free.
    source_currents : numpy.ndarray
        ``(2,)``: the sum of the source currents in the two cases.
    """
    coupled = electrical.coupled_open_response(freq, bus_idx)
    if coupled is not None:
        return coupled
    injection = np.asarray(electrical.i_vectors[freq], dtype=complex)
    unit = np.zeros_like(injection)
    unit[bus_idx] = 1.0
    potentials = factor.solve(np.column_stack([injection, unit]))
    return potentials, np.array([electrical.total_source_currents[freq], 0j])


def _earthing_columns(electrical, Y0: csc_matrix, factor, bus_idx: int,
                      fault_idx: int, freq: float):
    """
    The earthing network's response at the fault bus, one electrode removed.

    ``Y0`` is the solved matrix with the shunt at ``bus_idx`` taken out; the
    Thevenin loop closures of voltage sources are taken out as well, because
    they belong to the fault loop and not to the earthing network whose
    driving point ``Z_E`` is. Whether that network still earths
    the fault side is decided by structure, not by the solver: the group of
    buses connected to the fault bus through shields
    (:meth:`~groundinsight.electrical_network.ElectricalNetwork.bus_groups`)
    has to hold an electrode other than the one at ``bus_idx``. Its matrix is
    singular only up to rounding otherwise, and a solve returns about
    1e15 Ohm.

    * The group holds another electrode: the open-network values
      ``(Z0_FF, Z0_Fb, Z0_bb)`` of the Möbius form. Without a voltage source
      ``Y0`` is that network, and the two unit columns come from the
      factorisation the caller holds; with one, only the groups involved are
      factorised (:func:`~groundinsight.electrical_network.restricted_columns`),
      so a floating group elsewhere -- a source bus without electrode --
      cannot spoil them. Involved is, next to the fault's own group, what a
      trench couples to it
      (:meth:`~groundinsight.electrical_network.ElectricalNetwork.solvable_rows`).
    * The electrode at ``bus_idx`` is the group's only one: the driving point
      at the fault bus for an *ideal* electrode there (``bus_idx`` as the
      reference node). Every ampere injected at the fault bus leaves through
      that electrode, so ``Z_E = Z_B + `` this value for every electrode.
    * Neither: the fault side floats whatever the electrode at ``bus_idx``.

    Parameters
    ----------
    electrical : ElectricalNetwork
        The assembled system, for its Thevenin stamps and electrodes.
    Y0 : scipy.sparse.csc_matrix
        Solved matrix without the electrode at ``bus_idx``.
    factor : scipy.sparse.linalg.SuperLU
        The factorisation of ``Y0``.
    bus_idx, fault_idx : int
        Rows of the varied bus and of the fault bus.
    freq : float
        Frequency in Hz.

    Returns
    -------
    tuple or None
        ``("open", (Z0_FF, Z0_Fb, Z0_bb))``, ``("ideal", Z1_FF)``, or ``None``
        where ``Z_E`` does not exist for any electrode at ``bus_idx`` (or a
        group's matrix is numerically singular).
    """
    loops = electrical.thevenin_loop_admittances(freq)
    earthing = electrical.remove_loop_closures(Y0, freq) if loops else Y0
    labels = electrical.bus_groups(freq, earthing, loops=False)
    fault_group = labels == labels[fault_idx]
    earthed = electrical.earthed_buses(freq).copy()
    earthed[bus_idx] = False
    involved = electrical.solvable_rows(earthing, labels, fault_idx, earthed)

    if not np.any(fault_group & earthed):
        if not fault_group[bus_idx]:
            return None
        if bus_idx == fault_idx:
            return ("ideal", 0.0 + 0.0j)
        involved[bus_idx] = False
        columns = restricted_columns(earthing, involved, [fault_idx])
        if columns is None:
            return None
        return ("ideal", complex(columns[fault_idx, 0]))

    bus_earthed = bool(np.any((labels == labels[bus_idx]) & earthed))
    if not loops:
        columns = _unit_columns(factor, Y0.shape[0], [bus_idx, fault_idx])
    elif involved[bus_idx] and bus_earthed:
        columns = restricted_columns(earthing, involved, [bus_idx, fault_idx])
    else:
        # The varied bus lies outside what acts on the fault side: its
        # electrode cannot change Z_E (Z0_Fb = 0). Z0_bb is its own group's
        # driving point -- infinite where that group floats without the
        # electrode.
        fault_column = restricted_columns(earthing, involved, [fault_idx])
        if fault_column is None:
            return None
        z_bus = complex(np.inf, 0.0)
        around_bus = electrical.solvable_rows(earthing, labels, bus_idx, earthed)
        bus_column = restricted_columns(earthing, around_bus, [bus_idx]) if bus_earthed else None
        if bus_column is not None:
            z_bus = complex(bus_column[bus_idx, 0])
        return ("open", (complex(fault_column[fault_idx, 0]), 0.0 + 0.0j, z_bus))
    if columns is None:
        return None
    return ("open", (
        complex(columns[fault_idx, 1]),
        complex(columns[fault_idx, 0]),
        complex(columns[bus_idx, 0]),
    ))


def _unit_columns(factor, size: int, rows: List[int]) -> Optional[np.ndarray]:
    """
    Potentials for one ampere injected at each of some buses.

    Parameters
    ----------
    factor : scipy.sparse.linalg.SuperLU
        The factorisation of the nodal matrix.
    size : int
        Number of buses.
    rows : list of int
        Rows at which the ampere is injected, one column each.

    Returns
    -------
    numpy.ndarray or None
        ``(size, len(rows))`` voltages; ``None`` if the solve fails or is
        not finite.
    """
    units = np.zeros((size, len(rows)), dtype=complex)
    units[rows, np.arange(len(rows))] = 1.0
    try:
        columns = factor.solve(units)
    except (np.linalg.LinAlgError, RuntimeError):
        return None
    return columns if np.all(np.isfinite(columns)) else None

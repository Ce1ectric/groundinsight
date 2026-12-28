# models/electrode_coupling.py
r"""
Electrodes that influence each other through the soil, as an element of the network.

**What is modelled.** Every bus is tied to remote earth by an impedance of its
own. Where electrodes stand close together that is not enough: the current of
each also raises the soil at the others. A field program such as groundfield
calculates this once for all of them and gives their resistance matrix ``R``,

$$
\varphi_i = \sum_j R_{ij}\, I_j ,
$$

the potential of electrode ``i`` for the currents ``I_j`` that they lead into
the soil. An :class:`ElectrodeCoupling` takes this matrix into the network.
The network keeps the impedance ``Z_i`` it has for every electrode and adds
what the others do to it:

$$
u_i = Z_i\, I_i + \sum_{j \neq i} R_{ij}\, I_j .
$$

**What the matrix holds for.** It depends on where the electrodes are, on
their shape and on the soil. It does not depend on the lines between the
buses, on the fault, on the sources or on what is switched off, so none of
these needs a new field calculation: an electrode that is out of service
carries no current and raises nothing.

**Another specific earth resistance.** With all layers of the soil scaled by a
factor every entry scales with it. ``rho_Ohm_m`` holds the value of every bus
for which the matrix was calculated, and a pair follows the geometric mean of
the changes at its two ends, so a study that varies ``rho`` needs no new field
calculation either.

**The diagonal.** The network does not calculate with it. It is the resistance
the field program has for the electrode, and it shows whether both programs
mean the same one: :func:`mismatch_finding`.

**Limits.** The matrix holds resistances, the same at every frequency. The
inductive part of the coupling is missing. Between electrodes 25 m apart that
is up to 2 % of it at 250 Hz and 6 % at 1 kHz. Farther apart it is more, of a
coupling that counts less.
"""

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import polars as pl
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from .characteristic import CharacteristicProvenance

__all__ = ["ELECTRODE_COUPLING_SCHEMA", "ElectrodeCoupling"]

#: Column layout of :meth:`ElectrodeCoupling.to_frame`.
ELECTRODE_COUPLING_SCHEMA: Dict[str, Any] = {
    "coupling": pl.String,
    "bus_a": pl.String,
    "bus_b": pl.String,
    "resistance_Ohm": pl.Float64,
    "rho_Ohm_m": pl.Float64,
    "description": pl.String,
}

#: How far the two entries of a pair may differ, relative to the largest entry.
_ASYMMETRY = 1e-6
#: Smallest eigenvalue of the matrix relative to the resistances of the
#: electrodes themselves. Two electrodes far apart have 1, two in one place 0.
_LEAST_POWER = 1e-9
#: How far the impedance of a bus may differ from the resistance of its
#: electrode in the matrix before it is reported.
_MISMATCH = 0.2


class ElectrodeCoupling(BaseModel):
    r"""
    The resistance matrix of electrodes that influence each other through the soil.

    See the module docstring for what the network does with it. The usual way
    to get one is :func:`groundinsight.integrations.groundfield.adapt`.

    Attributes
    ----------
    name : str
        Name of the group of electrodes.
    description : str, optional
        A brief description.
    buses : tuple of str
        The buses of the electrodes, at least two.
    resistance_Ohm : tuple of tuple of float
        ``resistance_Ohm[i][j]`` is the potential of electrode ``i`` for one
        ampere that electrode ``j`` leads into the soil. Symmetric, no entry
        negative; the diagonal holds the resistance of each electrode itself.
    rho_Ohm_m : tuple of float
        ``specific_earth_resistance`` of every bus for which the matrix holds.
    provenance : CharacteristicProvenance, optional
        Where the matrix comes from.

    Examples
    --------
    A station and a house 25 m apart. The current of one raises the other by
    0.64 V per ampere:

    >>> import groundinsight as gi
    >>> pair = gi.ElectrodeCoupling(name="LV network 1", buses=("S1", "H1"),
    ...     resistance_Ohm=((8.0, 0.64), (0.64, 4.5)), rho_Ohm_m=(100.0, 100.0))
    >>> [[round(value, 9) for value in row] for row in pair.mutual_resistances([200.0, 200.0]).tolist()]
    [[0.0, 1.28], [1.28, 0.0]]
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: Optional[str] = None
    buses: Tuple[str, ...]
    resistance_Ohm: Tuple[Tuple[float, ...], ...]
    rho_Ohm_m: Tuple[float, ...]
    provenance: Optional[CharacteristicProvenance] = None

    @field_validator("buses")
    def _validate_buses(cls, value):
        """Require two buses or more, each of them once."""
        if len(value) < 2:
            raise ValueError(f"buses must name at least two buses, got {list(value)!r}.")
        twice = sorted({bus for bus in value if value.count(bus) > 1})
        if twice:
            raise ValueError(f"buses names {', '.join(map(repr, twice))} more than once.")
        return value

    @model_validator(mode="after")
    def _validate_matrix(self):
        """
        Require the resistance matrix of separate electrodes, one row per bus.

        Returns
        -------
        ElectrodeCoupling
            The validated element.

        Raises
        ------
        ValueError
            If the shape does not fit, a value is not finite, a specific
            earth resistance or an entry of the diagonal is not positive, an
            entry is negative, the matrix is not symmetric, or no electrodes
            can have it.
        """
        matrix = _checked_shape(self.buses, self.resistance_Ohm, self.rho_Ohm_m)
        _refuse_asymmetric(self.buses, matrix)
        problem = overcoupled(self.buses, np.diag(matrix), matrix)
        if problem:
            raise ValueError(f"resistance_Ohm is not the matrix of separate electrodes: {problem}")
        return self

    def mutual_resistances(self, rho: Sequence[float]) -> np.ndarray:
        """
        What the electrodes raise each other to, for given specific earth resistances.

        Parameters
        ----------
        rho : sequence of float
            Specific earth resistance of every bus in Ohm*m.

        Returns
        -------
        numpy.ndarray
            One row per bus in Ohm, zero on the diagonal.

        Examples
        --------
        See the class.
        """
        root = np.sqrt(np.asarray(rho, dtype=float) / np.asarray(self.rho_Ohm_m))
        matrix = np.array(self.resistance_Ohm)
        mutual = (matrix + matrix.T) / 2 * np.outer(root, root)
        np.fill_diagonal(mutual, 0.0)
        return mutual

    def without(self, buses: Iterable[str]) -> Optional["ElectrodeCoupling"]:
        """
        The coupling of the other electrodes.

        Parameters
        ----------
        buses : iterable of str
            Buses to leave out.

        Returns
        -------
        ElectrodeCoupling or None
            ``None`` if fewer than two are left.

        Examples
        --------
        >>> import groundinsight as gi
        >>> three = gi.ElectrodeCoupling(name="n", buses=("A", "B", "C"),
        ...     resistance_Ohm=((8, 1, 2), (1, 9, 3), (2, 3, 7)), rho_Ohm_m=(100, 100, 100))
        >>> three.without(["B"]).resistance_Ohm
        ((8.0, 2.0), (2.0, 7.0))
        """
        out = set(buses)
        kept = [place for place, bus in enumerate(self.buses) if bus not in out]
        if len(kept) < 2:
            return None
        return ElectrodeCoupling(
            name=self.name,
            description=self.description,
            buses=[self.buses[i] for i in kept],
            resistance_Ohm=[[self.resistance_Ohm[i][j] for j in kept] for i in kept],
            rho_Ohm_m=[self.rho_Ohm_m[i] for i in kept],
            provenance=self.provenance,
        )

    def to_frame(self) -> pl.DataFrame:
        """
        The matrix as a table, one row per pair and one per electrode.

        Returns
        -------
        polars.DataFrame
            Columns of :data:`ELECTRODE_COUPLING_SCHEMA`: ``coupling`` (the
            name), ``bus_a``, ``bus_b``, ``resistance_Ohm``, ``rho_Ohm_m``
            (in the rows of the diagonal, ``bus_a == bus_b``) and
            ``description`` (in the first row).

        Examples
        --------
        >>> import groundinsight as gi
        >>> pair = gi.ElectrodeCoupling(name="n", buses=("S1", "H1"),
        ...     resistance_Ohm=((8.0, 0.64), (0.64, 4.5)), rho_Ohm_m=(100.0, 100.0))
        >>> pair.to_frame().select("bus_a", "bus_b", "resistance_Ohm").rows()
        [('S1', 'S1', 8.0), ('S1', 'H1', 0.64), ('H1', 'H1', 4.5)]
        """
        return pl.DataFrame(
            [
                (
                    self.name, a, b, self.resistance_Ohm[i][j], self.rho_Ohm_m[i] if i == j else None,
                    self.description if i == j == 0 else None,
                )
                for i, a in enumerate(self.buses) for j, b in enumerate(self.buses) if i <= j
            ],
            schema=ELECTRODE_COUPLING_SCHEMA, orient="row",
        )

    def __str__(self):
        return f"ElectrodeCoupling(name={self.name}, buses={list(self.buses)})"


def _checked_shape(
    buses: Sequence[str], resistance_Ohm: Sequence[Sequence[float]], rho_Ohm_m: Sequence[float]
) -> np.ndarray:
    """
    The matrix as an array, once its shape and values fit.

    Parameters
    ----------
    buses : sequence of str
        The buses.
    resistance_Ohm : sequence of sequence of float
        The matrix as given.
    rho_Ohm_m : sequence of float
        The specific earth resistances.

    Returns
    -------
    numpy.ndarray
        The matrix.

    Raises
    ------
    ValueError
        If the shape does not fit, a value is not finite, a specific earth
        resistance or an entry of the diagonal is not positive, or an entry
        is negative.
    """
    size = len(buses)
    _refuse_bad_rho(rho_Ohm_m, size)
    if len(resistance_Ohm) != size or any(len(row) != size for row in resistance_Ohm):
        raise ValueError(f"resistance_Ohm must have {size} rows of {size} values, one for each of the buses.")
    matrix = np.array(resistance_Ohm)
    if not np.isfinite(matrix).all() or (matrix < 0).any() or not (np.diag(matrix) > 0).all():
        raise ValueError(
            "resistance_Ohm must hold finite values, positive ones on the diagonal and no negative ones beside it."
        )
    return matrix


def _refuse_bad_rho(rho_Ohm_m: Sequence[float], size: int) -> None:
    """
    Refuse a specific earth resistance that is not one positive value per bus.

    Parameters
    ----------
    rho_Ohm_m : sequence of float
        The specific earth resistances.
    size : int
        How many buses there are.

    Raises
    ------
    ValueError
        If the length does not match ``size``, or a value is not finite and
        positive.
    """
    if len(rho_Ohm_m) != size or not all(math.isfinite(rho) and rho > 0 for rho in rho_Ohm_m):
        raise ValueError(f"rho_Ohm_m must hold one positive value for each of the {size} buses.")


def _refuse_asymmetric(buses: Sequence[str], matrix: np.ndarray) -> None:
    """
    Refuse a matrix that is not symmetric enough.

    Parameters
    ----------
    buses : sequence of str
        The buses, for the message.
    matrix : numpy.ndarray
        The resistance matrix.

    Raises
    ------
    ValueError
        If two entries of a pair differ by more than :data:`_ASYMMETRY`.
    """
    i, j = np.unravel_index(np.abs(matrix - matrix.T).argmax(), matrix.shape)
    if abs(matrix[i, j] - matrix[j, i]) > _ASYMMETRY * matrix.max():
        raise ValueError(
            f"resistance_Ohm must be symmetric, but between {buses[i]!r} and {buses[j]!r} it holds "
            f"{matrix[i, j]:g} and {matrix[j, i]:g}."
        )


def overcoupled(buses: Sequence[str], own: np.ndarray, mutual: np.ndarray) -> str:
    """
    Why electrodes cannot have these resistances, or an empty text.

    Internal API: also used by :mod:`groundinsight._electrodes`.

    Whatever currents electrodes lead into the soil, together they take up
    power. That is the case if the resistance matrix is positive definite,
    and it does not depend on how large the resistances are: the matrix is
    looked at relative to those of the electrodes themselves.

    Parameters
    ----------
    buses : sequence of str
        Names of the buses.
    own : numpy.ndarray
        Resistance of every electrode itself in Ohm.
    mutual : numpy.ndarray
        Mutual resistances in Ohm; the diagonal is not read.

    Returns
    -------
    str
        One or two sentences that name the pair with the strongest coupling.
    """
    root = np.sqrt(np.maximum(own, 0.0))
    ratio = np.zeros(mutual.shape)
    with np.errstate(divide="ignore"):
        np.divide(mutual, np.outer(root, root), out=ratio, where=mutual > 0)
    np.fill_diagonal(ratio, 0.0)
    i, j = np.unravel_index(ratio.argmax(), ratio.shape)
    if ratio[i, j] < 1 and np.linalg.eigvalsh(ratio + np.eye(len(buses)))[0] > _LEAST_POWER:
        return ""
    return (
        "with it they would give off power instead of taking it up. The strongest coupling is that of "
        f"{buses[i]!r} and {buses[j]!r}, {mutual[i, j]:.4g} Ohm between electrodes of {own[i]:.4g} and "
        f"{own[j]:.4g} Ohm."
    )


def refuse_shared_electrodes(couplings: Iterable[ElectrodeCoupling]) -> None:
    """
    Refuse couplings that have an electrode in common.

    Internal API: also used by :class:`groundinsight.Network` and
    :mod:`groundinsight._electrodes`.

    Two field calculations with the same electrode leave open what the others
    of one do to those of the other.

    Parameters
    ----------
    couplings : iterable of ElectrodeCoupling
        The couplings of a network.

    Raises
    ------
    ValueError
        If a bus belongs to two of them.
    """
    owner: Dict[str, str] = {}
    for coupling in couplings:
        for bus in coupling.buses:
            if owner.setdefault(bus, coupling.name) != coupling.name:
                raise ValueError(
                    f"Bus '{bus}' belongs to the electrode couplings '{owner[bus]}' and '{coupling.name}'. "
                    "Electrodes that influence each other belong in one field calculation: calculate both "
                    "groups together and enter them as one coupling."
                )


def refuse_unknown_buses(couplings: Iterable[ElectrodeCoupling], buses: Iterable[str]) -> None:
    """
    Refuse a coupling with a bus that is not in the network.

    Internal API: also used by :class:`groundinsight.Network` and
    :mod:`groundinsight._electrodes`.

    Parameters
    ----------
    couplings : iterable of ElectrodeCoupling
        The couplings.
    buses : iterable of str
        The buses of the network.

    Raises
    ------
    ValueError
        If a bus is missing.
    """
    there = set(buses)
    for coupling in couplings:
        unknown = [bus for bus in coupling.buses if bus not in there]
        if unknown:
            raise ValueError(
                f"Electrode coupling '{coupling.name}' names {', '.join(map(repr, unknown))}, which the network has "
                "no bus for."
            )


def mismatch_finding(network: Any, coupling: ElectrodeCoupling) -> Optional[Tuple[str, List[Tuple[str, str]]]]:
    """
    Electrodes that are not the same in the network and in a coupling.

    Internal API: shared by :func:`~groundinsight.check_network` and
    :func:`groundinsight.integrations.groundfield.adapt`; not exported from
    ``groundinsight`` and free to change in any release.

    The impedance of the bus is compared with the diagonal of the matrix at
    the lowest frequency above 0 Hz.

    Parameters
    ----------
    network : Network
        The network.
    coupling : ElectrodeCoupling
        The coupling; the network has all of its buses.

    Returns
    -------
    tuple of (str, list of (str, str)), optional
        Message and elements, ``None`` if all are the same.
    """
    frequency = min((f for f in network.frequencies if f > 0), default=None)
    differing = []
    for name, own, rho in zip(coupling.buses, np.diag(coupling.resistance_Ohm), coupling.rho_Ohm_m, strict=True):
        size = _impedance_of(network.buses[name], frequency)
        field = float(own) * network.buses[name].specific_earth_resistance / rho
        if math.isfinite(size) and abs(size / field - 1) > _MISMATCH:
            differing.append((name, size, field))
    if not differing:
        return None
    shown = ", ".join(f"{bus!r} ({size:.3g} instead of {field:.3g} Ohm)" for bus, size, field in differing[:3])
    more = f" and {len(differing) - 3} more" if len(differing) > 3 else ""
    return (
        f"Electrode coupling '{coupling.name}': the earthing impedance of {shown}{more} differs from the resistance "
        "the coupling was calculated with. Shape, size and soil of an electrode should be the same in both "
        "programs: calculate the coupling again, or take the impedance of the bus from the same field "
        "calculation.",
        [("electrode_coupling", coupling.name)] + [("bus", bus) for bus, _, _ in differing],
    )


def _impedance_of(bus: Any, frequency: Optional[float]) -> float:
    """Magnitude of the earthing impedance of a bus in Ohm, NaN out of service or without one."""
    impedance = (bus.impedance or {}).get(frequency) if bus.active else None
    return math.nan if impedance is None else abs(complex(impedance.real, impedance.imag))

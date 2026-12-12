# groundinsight/library/earth_return.py
r"""
Carson's earth-return term of a conductor, as a formula string and as a number.

Every branch type of the library is built from loops of one conductor with
the earth as return. In Carson's closed form with the equivalent depth
$D_E = 658\sqrt{\rho/f}$ m, the loop of a conductor of radius $r$ (or the
coupling of two conductors at the distance $r$) is, per km,

$$
E(r) = \pi^2 10^{-4} f + j\,4\pi 10^{-4} f \ln\frac{D_E}{r}
\quad [\Omega/\mathrm{km}].
$$

The builders of cables and of overhead lines write this term into the formula
strings of a :class:`~groundinsight.BranchType`; it stands here once, so that
both families use the same expression. The derivation and the comparison with
Pollaczek's and Carson's integrals are on the documentation page "Types from
data sheets".
"""

import math

__all__ = ["earth_term", "earth_value", "loop_term"]


def earth_term(radius_m: float) -> str:
    """
    Carson's earth-return term ``E(r)`` per km, as a formula in ``f`` and ``rho``.

    Internal API: shared by the builders of the library, not exported from
    ``groundinsight``.

    Parameters
    ----------
    radius_m : float
        Geometric mean radius of the conductor, or the distance of two
        conductors for their coupling, in m.

    Returns
    -------
    str
        The term, without enclosing parentheses.
    """
    return f"pi**2*1e-4*f + j*4*pi*1e-4*f*log(658*sqrt(rho/f)/{radius_m!r})"


def loop_term(resistance: str, radius_m: float) -> str:
    """
    The loop ``(R + E(r))`` of a conductor with earth return, per km.

    Internal API: shared by the builders of the library, not exported from
    ``groundinsight``.

    Parameters
    ----------
    resistance : str
        Resistance of the conductor in Ohm/km as it is to stand in the
        formula; empty for a coupling, which has none.
    radius_m : float
        Geometric mean radius or distance in m.

    Returns
    -------
    str
        ``(R + E(r))``, or ``(E(r))`` without resistance.
    """
    return f"({resistance} + {earth_term(radius_m)})" if resistance else f"({earth_term(radius_m)})"


def earth_value(radius_m: float, rho: float, f: float) -> complex:
    """
    Carson's earth-return term ``E(r)`` per km as a number.

    Internal API: shared by the builders of the library, not exported from
    ``groundinsight``.

    Parameters
    ----------
    radius_m : float
        Geometric mean radius or distance in m.
    rho : float
        Specific earth resistance in Ohm*m.
    f : float
        Frequency in Hz.

    Returns
    -------
    complex
        The term in Ohm/km.
    """
    return complex(math.pi**2 * 1e-4 * f, 4 * math.pi * 1e-4 * f * math.log(658 * math.sqrt(rho / f) / radius_m))

# scripts/lowest_versions.py

"""
List the lowest version ``pyproject.toml`` allows of every runtime dependency.

Why
    CI installs the versions of ``poetry.lock``, which are recent ones. A lower
    bound that is too low goes unnoticed there. groundinsight 2026.12.2 allowed
    pydantic 2.12, with which a copied network kept its old impedances, and
    sympy 1.13, with which a formula with ``Max`` of the frequency failed. The
    CI job ``lowest`` installs what this script prints and runs the suite.

What is listed
    Every entry of ``[tool.poetry.dependencies]`` except Python, the optional
    ones of the extras included. What these packages need themselves is not
    listed; it stays at the version of the lock file unless one of the listed
    versions asks for an older one.

Usage::

    python scripts/lowest_versions.py > lowest.txt
    python -m pip install --requirement lowest.txt
"""

import re
import sys
import tomllib
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parents[1]

#: The two ways a lower bound is written in ``pyproject.toml``.
_LOWER_BOUND = re.compile(r"(?:\^|>=)(\d+(?:\.\d+)*)")


def lowest_version(constraint: str) -> str:
    """
    The lowest version a Poetry constraint allows.

    Parameters
    ----------
    constraint : str
        For example ``"^2.1.0"`` or ``">=1.5,<3.0"``.

    Returns
    -------
    str
        The version of the lower bound, ``"2.1.0"`` and ``"1.5"`` here.

    Raises
    ------
    ValueError
        If the constraint has no lower bound, more than one, or one that
        excludes its own version (``">1.5"``).
    """
    parts = [part.strip() for part in constraint.split(",")]
    bounds = [match[1] for part in parts if (match := _LOWER_BOUND.fullmatch(part))]
    if len(bounds) != 1:
        raise ValueError(f"no single lower bound in {constraint!r}")
    return bounds[0]


def lowest_requirements(pyproject: Path) -> List[str]:
    """
    One ``name==version`` line per runtime dependency, at its lower bound.

    Parameters
    ----------
    pyproject : Path
        The ``pyproject.toml`` to read.

    Returns
    -------
    list of str
        Requirements for pip, in the order of the file.
    """
    document = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    requirements = []
    for name, spec in document["tool"]["poetry"]["dependencies"].items():
        if name == "python":
            continue
        constraint = spec["version"] if isinstance(spec, dict) else spec
        requirements.append(f"{name}=={lowest_version(constraint)}")
    return requirements


def main() -> None:
    """Write the requirements of the repository to standard output."""
    for requirement in lowest_requirements(ROOT / "pyproject.toml"):
        sys.stdout.write(f"{requirement}\n")


if __name__ == "__main__":
    main()

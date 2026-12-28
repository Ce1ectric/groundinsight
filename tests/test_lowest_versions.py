# tests/test_lowest_versions.py

"""
The lowest allowed versions, as the CI job ``lowest`` installs them.

``scripts/lowest_versions.py`` reads them from ``pyproject.toml``. The other CI
jobs install the recent versions of ``poetry.lock``, so a lower bound that is
too low shows up nowhere else: until 2026.12.3 the bounds allowed a pydantic
with which a copied network kept its old impedances, and a sympy with which
``Max`` of the frequency failed. The job itself is checked with the other
workflows in ``test_audit_pass19_workflows.py``.
"""

import importlib.util
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "lowest_versions.py"


def _module():
    """
    The script as a module; ``scripts`` is no part of the package.

    Returns
    -------
    module
        ``scripts/lowest_versions.py``.
    """
    spec = importlib.util.spec_from_file_location("lowest_versions", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _constraints() -> dict:
    """
    The runtime dependencies as written in ``pyproject.toml``.

    Returns
    -------
    dict
        Name to constraint, without Python, with the optional ones.
    """
    document = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    entries = document["tool"]["poetry"]["dependencies"]
    return {
        name: entry["version"] if isinstance(entry, dict) else entry
        for name, entry in entries.items()
        if name != "python"
    }


def _specifiers(constraint: str) -> SpecifierSet:
    """
    A Poetry constraint in the notation of PEP 440.

    Parameters
    ----------
    constraint : str
        A caret constraint above version 1, or comparisons separated by commas.

    Returns
    -------
    SpecifierSet
        ``>=2.1.0,<3`` for ``^2.1.0``; comparisons as they are.
    """
    if constraint.startswith("^"):
        version = Version(constraint[1:])
        assert version.major > 0, constraint
        return SpecifierSet(f">={version},<{version.major + 1}")
    return SpecifierSet(constraint)


def test_the_script_lists_every_runtime_dependency_at_its_lower_bound():
    """Run as the CI job runs it. The second way reads the bounds with
    ``packaging``: the version is allowed, and the bound names no other."""
    printed = subprocess.run(
        [sys.executable, str(SCRIPT)], check=True, capture_output=True, encoding="utf-8"
    ).stdout
    listed = {
        requirement.name: next(iter(requirement.specifier))
        for requirement in map(Requirement, printed.splitlines())
    }
    constraints = _constraints()
    assert {"pydantic", "numpy", "scipy", "sympy", "pandapower"} <= set(constraints)
    assert list(listed) == list(constraints)
    for name, pin in listed.items():
        allowed = _specifiers(constraints[name])
        assert pin.operator == "=="
        assert pin.version in allowed
        lower = [Version(s.version) for s in allowed if s.operator == ">="]
        assert lower == [Version(pin.version)], name


def test_the_lock_holds_nothing_below_a_lower_bound():
    """A bound above the locked version would make ``poetry install`` fail."""
    lock = tomllib.loads((ROOT / "poetry.lock").read_text(encoding="utf-8"))
    locked = {package["name"]: Version(package["version"]) for package in lock["package"]}
    for requirement in _module().lowest_requirements(ROOT / "pyproject.toml"):
        name, version = requirement.split("==")
        assert locked[name] >= Version(version), name


@pytest.mark.parametrize(
    "constraint, lowest",
    [
        ("^2.1.0", "2.1.0"),
        ("^1.14", "1.14"),
        (">=1.5,<3.0", "1.5"),
        ("<3.0, >=1.5", "1.5"),
        (">=13.0.0", "13.0.0"),
    ],
)
def test_lower_bound_of_a_constraint(constraint, lowest):
    assert _module().lowest_version(constraint) == lowest


@pytest.mark.parametrize(
    "constraint", ["*", "", "<3.0", ">1.5", "~1.5", "1.5", "==1.5", ">=1.5,>=2.0", "^1.5 || ^2.0"]
)
def test_a_constraint_without_one_lower_bound_is_refused(constraint):
    """A dependency that is left out silently would be tested nowhere."""
    with pytest.raises(ValueError, match="no single lower bound"):
        _module().lowest_version(constraint)

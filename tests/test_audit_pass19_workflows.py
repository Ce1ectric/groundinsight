# tests/test_audit_pass19_workflows.py

"""
GitHub workflows: test matrix and hardening (audit pass 19, F10, REL6, REL7,
SEC3, SEC4, STD11).

F10 / REL6 -- with the floor at ``^3.12`` the CI has to back the claim: the
suite runs on 3.12, 3.13 and 3.14. Before this pass the matrix was 3.13/3.14,
which matched the old ``^3.13`` floor.

REL7 -- CI ran on ubuntu only. Windows now runs the two ends of the supported
range, with the settings its runners need: bash as the shell, the Agg
matplotlib backend, no cached virtualenv, and a single coverage upload. macOS
runs them in a workflow of its own that is started by hand: GitHub often has
no free macOS machine, and a pull request must not wait for one.

SEC3 -- every action was referenced by a moving tag, and
``pypa/gh-action-pypi-publish`` by the moving *branch* ``release/v1`` inside
the job that holds ``id-token: write``: whoever controls that branch controls
what runs with the OIDC token that publishes to PyPI. Every reference is now
a full commit SHA with the version as a comment, which Dependabot keeps
current.

SEC4 -- no workflow declared a top-level ``permissions`` block, so jobs
inherited the repository's default token scope, which can be read/write.
Every workflow now defaults to ``contents: read``; the three jobs that need
more (publish, GitHub release, docs deploy) say so themselves. Checkouts in
jobs that never push also drop the token from ``.git/config``
(``persist-credentials: false``), so a later step -- a dependency's install
hook, say -- cannot pick it up.

STD11 / DOC15 -- ``docs.yml`` deployed with ``mkdocs gh-deploy`` and no
``--strict``: the pull-request job built strictly, but a push to ``main``
published whatever built, warnings included.

CI strict mode -- these YAML cross-checks and the bandit check were skipped in
CI, because the test job installs only the ``dev`` group and PyYAML sat in the
``docs`` group, bandit in none (and hypothesis, for PQ-INV, in none either).
All three are in ``dev`` now, and the test jobs set ``GROUNDINSIGHT_CI=1``,
under which ``tests/conftest.py`` turns a skip for a missing import into a
failure.

Poetry -- an action fetched Poetry's installer script from
raw.githubusercontent.com in a single attempt. HTTP 503 from there failed five
jobs between 26 and 28 December 2026 before a test had run. Every job now
installs the pinned Poetry with pip, from the server that all other packages
come from, and pip repeats a failed request.

The workflow files are read as text, so every property has a
dependency-free primary check. The same property is checked a second time on
the PyYAML document, which guards the hand-written text checks against a
layout they do not understand; outside CI that second check skips when
PyYAML is not installed.
"""

from __future__ import annotations

import itertools
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import pytest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
WORKFLOW_NAMES = sorted(path.name for path in WORKFLOWS.glob("*.yml"))

#: The only (workflow, job, scope) triples that may hold a write scope.
_WRITE_SCOPES = {
    ("docs.yml", "build-and-deploy", "contents"),  # gh-deploy pushes gh-pages
    ("release.yml", "publish-pypi", "id-token"),  # OIDC for Trusted Publishing
    ("release.yml", "github-release", "contents"),  # creates the release
}

#: Jobs whose checkout must keep the token: they push with git.
_PUSHING_JOBS = {("docs.yml", "build-and-deploy")}

_USES = re.compile(
    r"^\s*(?:-\s+)?uses:\s*(?P<ref>[^\s#]+)(?:\s+#\s*(?P<comment>.*?))?\s*$"
)
_SHA_PINNED = re.compile(r"^[\w.-]+/[\w.-]+(?:/[^@\s]+)?@[0-9a-f]{40}$")
_VERSION_COMMENT = re.compile(r"^v\d+\.\d+\.\d+$")


def _text(name: str) -> str:
    """
    Read one workflow file.

    Parameters
    ----------
    name : str
        File name below ``.github/workflows``.

    Returns
    -------
    str
        The file content.
    """
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def _yaml(name: str) -> dict:
    """
    Parse one workflow file with PyYAML; skip without it (fail in CI strict mode).

    Parameters
    ----------
    name : str
        File name below ``.github/workflows``.

    Returns
    -------
    dict
        The parsed document. Note that YAML 1.1 reads the key ``on`` as
        ``True``.
    """
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(_text(name))


def _declared_pythons() -> List[str]:
    """
    The supported minor versions: from the declared floor up to 3.14.

    Returns
    -------
    list of str
        For example ``["3.12", "3.13", "3.14"]`` for ``python = "^3.12"``.
    """
    constraint = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "tool"
    ]["poetry"]["dependencies"]["python"]
    floor = int(re.fullmatch(r"\^3\.(\d+)", constraint).group(1))
    return [f"3.{minor}" for minor in range(floor, 15)]


def _flow_list(text: str, key: str) -> List[str]:
    """
    Items of the first ``key: [a, "b", ...]`` flow sequence in ``text``.

    Parameters
    ----------
    text : str
        Workflow source.
    key : str
        Mapping key whose value is a flow sequence.

    Returns
    -------
    list of str
        The items with surrounding quotes removed.
    """
    match = re.search(rf"^\s*{re.escape(key)}:\s*\[([^\]]*)\]", text, re.MULTILINE)
    assert match is not None, f"no flow sequence for {key!r}"
    return [item.strip().strip("'\"") for item in match.group(1).split(",") if item.strip()]


def _text_test_matrix(text: str) -> Set[Tuple[str, str]]:
    """
    Expand the ``test`` job matrix of ``ci.yml`` from the text alone.

    Supports exactly the layout used there: ``os`` and ``python-version`` as
    flow sequences, plus an optional ``include`` list of ``os`` /
    ``python-version`` pairs that add combinations.

    Parameters
    ----------
    text : str
        Source of ``ci.yml``.

    Returns
    -------
    set of tuple
        ``(os, python-version)`` combinations.
    """
    combos = set(itertools.product(_flow_list(text, "os"), _flow_list(text, "python-version")))
    for os_name, version in re.findall(
        r"^\s*-\s*os:\s*(\S+)\s*\n\s*python-version:\s*['\"]?([0-9.]+)['\"]?",
        text,
        re.MULTILINE,
    ):
        combos.add((os_name, version))
    return combos


def _yaml_test_matrix(document: dict) -> Set[Tuple[str, str]]:
    """
    Expand the ``test`` job matrix from the parsed document.

    Follows GitHub's rules for the keys used here: the product of the list
    axes, minus ``exclude`` entries, plus ``include`` entries that do not
    match an existing combination.

    Parameters
    ----------
    document : dict
        Parsed ``ci.yml``.

    Returns
    -------
    set of tuple
        ``(os, python-version)`` combinations.
    """
    matrix = document["jobs"]["test"]["strategy"]["matrix"]
    combos = {
        (str(os_name), str(version))
        for os_name, version in itertools.product(matrix["os"], matrix["python-version"])
    }
    for entry in matrix.get("exclude", []):
        combos.discard((str(entry["os"]), str(entry["python-version"])))
    for entry in matrix.get("include", []):
        combos.add((str(entry["os"]), str(entry["python-version"])))
    return combos


# ---------------------------------------------------------------------------
# F10 / REL6 -- every supported Python is tested
# ---------------------------------------------------------------------------


def test_ci_tests_every_supported_python_on_linux():
    """F10: ubuntu runs the full range 3.12 / 3.13 / 3.14."""
    expected = {("ubuntu-latest", version) for version in _declared_pythons()}
    assert _declared_pythons() == ["3.12", "3.13", "3.14"]
    assert expected <= _text_test_matrix(_text("ci.yml"))


def test_ci_matrix_text_and_yaml_expansion_agree():
    """Second method for the matrix: GitHub's expansion on the parsed file."""
    assert _yaml_test_matrix(_yaml("ci.yml")) == _text_test_matrix(_text("ci.yml"))


# ---------------------------------------------------------------------------
# Text helpers for SEC3 / SEC4
# ---------------------------------------------------------------------------


def _indent(line: str) -> int:
    """
    Number of leading spaces of ``line``.

    Parameters
    ----------
    line : str
        A source line.

    Returns
    -------
    int
        The indentation width.
    """
    return len(line) - len(line.lstrip(" "))


def _is_content(line: str) -> bool:
    """
    Whether ``line`` carries YAML content (not blank, not a pure comment).

    Parameters
    ----------
    line : str
        A source line.

    Returns
    -------
    bool
        ``True`` for a content line.
    """
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _uses(text: str) -> List[Tuple[int, str, Optional[str]]]:
    """
    Every ``uses:`` reference of a workflow, with its trailing comment.

    Parameters
    ----------
    text : str
        Workflow source.

    Returns
    -------
    list of tuple
        ``(line number, reference, comment or None)``.
    """
    found = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        match = _USES.match(line)
        if match:
            found.append((lineno, match.group("ref"), match.group("comment")))
    return found


def _mapping_below(lines: List[str], index: int) -> Dict[str, str]:
    """
    The ``key: value`` pairs nested directly below ``lines[index]``.

    Parameters
    ----------
    lines : list of str
        Source lines.
    index : int
        Index of the parent key line.

    Returns
    -------
    dict
        Child keys mapped to their scalar values (comments and quotes removed).
    """
    parent = _indent(lines[index])
    out: Dict[str, str] = {}
    child = None
    for line in lines[index + 1 :]:
        if not _is_content(line):
            continue
        if _indent(line) <= parent:
            break
        if child is None:
            child = _indent(line)
        if _indent(line) == child:
            key, _, value = line.split("#", 1)[0].strip().partition(":")
            out[key.strip()] = value.strip().strip("'\"")
    return out


def _permissions_at(lines: List[str], indent: int) -> Optional[Dict[str, str]]:
    """
    The ``permissions`` block whose key sits at ``indent`` in ``lines``.

    Parameters
    ----------
    lines : list of str
        Source lines of a workflow or of one job.
    indent : int
        Indentation of the ``permissions:`` key to look for.

    Returns
    -------
    dict or None
        Scope -> access. An inline value (``read-all``, ``{}``) is returned
        as ``{"*": value}``; ``None`` when there is no such block.
    """
    for index, line in enumerate(lines):
        if _is_content(line) and _indent(line) == indent and line.strip().startswith(
            "permissions:"
        ):
            inline = line.split("#", 1)[0].strip()[len("permissions:") :].strip()
            return {"*": inline} if inline else _mapping_below(lines, index)
    return None


def _jobs(text: str) -> Dict[str, List[str]]:
    """
    Split a workflow into its jobs.

    Parameters
    ----------
    text : str
        Workflow source.

    Returns
    -------
    dict
        Job id -> the job's source lines (header line excluded).
    """
    jobs: Dict[str, List[str]] = {}
    in_jobs = False
    job_indent = None
    current = None
    for line in text.splitlines():
        if not _is_content(line):
            if current is not None:
                jobs[current].append(line)
            continue
        if _indent(line) == 0:
            in_jobs = line.split("#", 1)[0].strip() == "jobs:"
            current = None
            continue
        if not in_jobs:
            continue
        if job_indent is None:
            job_indent = _indent(line)
        if _indent(line) == job_indent:
            current = line.split("#", 1)[0].strip().rstrip(":")
            jobs[current] = []
        elif current is not None:
            jobs[current].append(line)
    return jobs


def _key_indent(job_lines: List[str]) -> int:
    """
    Indentation of a job's own keys (``runs-on``, ``steps`` ...).

    Parameters
    ----------
    job_lines : list of str
        Lines of one job, as returned by :func:`_jobs`.

    Returns
    -------
    int
        The smallest indentation of a content line.
    """
    return min(_indent(line) for line in job_lines if _is_content(line))


def _steps(job_lines: List[str]) -> List[str]:
    """
    The source of each step of one job.

    Parameters
    ----------
    job_lines : list of str
        Lines of one job, as returned by :func:`_jobs`.

    Returns
    -------
    list of str
        One string per step, in order.
    """
    key = _key_indent(job_lines)
    start = next(
        (
            i
            for i, line in enumerate(job_lines)
            if _is_content(line) and _indent(line) == key and line.strip() == "steps:"
        ),
        None,
    )
    if start is None:
        return []
    steps: List[List[str]] = []
    item = None
    for line in job_lines[start + 1 :]:
        if _is_content(line) and _indent(line) <= key:
            break
        if _is_content(line) and line.lstrip().startswith("- "):
            if item is None:
                item = _indent(line)
            if _indent(line) == item:
                steps.append([])
        if steps:
            steps[-1].append(line)
    return ["\n".join(step) for step in steps]


def _text_permissions(name: str) -> Tuple[Optional[Dict[str, str]], Dict[str, Optional[Dict[str, str]]]]:
    """
    Top-level and per-job ``permissions`` of a workflow, from the text.

    Parameters
    ----------
    name : str
        File name below ``.github/workflows``.

    Returns
    -------
    tuple
        ``(workflow permissions or None, {job id: permissions or None})``.
    """
    text = _text(name)
    top = _permissions_at(text.splitlines(), 0)
    per_job = {
        job: _permissions_at(lines, _key_indent(lines)) for job, lines in _jobs(text).items()
    }
    return top, per_job


def _yaml_permissions(name: str) -> Tuple[Optional[Dict[str, str]], Dict[str, Optional[Dict[str, str]]]]:
    """
    Top-level and per-job ``permissions`` of a workflow, from PyYAML.

    Parameters
    ----------
    name : str
        File name below ``.github/workflows``.

    Returns
    -------
    tuple
        Same shape as :func:`_text_permissions`.
    """

    def normalise(value):
        """Map a parsed ``permissions`` value onto the text helper's shape."""
        if value is None:
            return None
        if isinstance(value, dict):
            return {str(k): str(v) for k, v in value.items()}
        return {"*": str(value)}

    document = _yaml(name)
    return normalise(document.get("permissions")), {
        job: normalise(spec.get("permissions")) for job, spec in document["jobs"].items()
    }


# ---------------------------------------------------------------------------
# SEC3 -- actions pinned to commit SHAs
# ---------------------------------------------------------------------------


def test_the_workflow_set_is_the_expected_one():
    """Guards the parametrisation below against an empty or moved glob."""
    assert {"ci.yml", "docs.yml", "release.yml"} <= set(WORKFLOW_NAMES)


@pytest.mark.parametrize("name", WORKFLOW_NAMES)
def test_every_action_is_pinned_to_a_full_commit_sha(name):
    references = _uses(_text(name))
    assert references, f"{name} uses no action at all?"
    unpinned = [
        (lineno, ref)
        for lineno, ref, _ in references
        if not ref.startswith("./") and not _SHA_PINNED.match(ref)
    ]
    assert unpinned == [], f"{name}: not pinned to a 40-hex commit SHA: {unpinned}"


@pytest.mark.parametrize("name", WORKFLOW_NAMES)
def test_every_pin_names_its_release(name):
    """The trailing ``# vX.Y.Z`` is what Dependabot and a reviewer read."""
    missing = [
        (lineno, ref, comment)
        for lineno, ref, comment in _uses(_text(name))
        if not ref.startswith("./") and not (comment and _VERSION_COMMENT.match(comment))
    ]
    assert missing == [], f"{name}: pin without a '# vX.Y.Z' comment: {missing}"


def test_the_publish_action_is_pinned_in_the_job_holding_the_oidc_token():
    """The concrete case SEC3 is about: ``@release/v1`` with ``id-token: write``."""
    text = _text("release.yml")
    assert not any("@release/" in ref for _, ref, _ in _uses(text))
    publish = _jobs(text)["publish-pypi"]
    references = [ref for _, ref, _ in _uses("\n".join(publish))]
    assert any(ref.startswith("pypa/gh-action-pypi-publish@") for ref in references)
    assert all(_SHA_PINNED.match(ref) for ref in references), references


@pytest.mark.parametrize("name", WORKFLOW_NAMES)
def test_text_and_yaml_find_the_same_action_references(name):
    """Second method: every ``uses`` of the parsed document, job and step level."""
    document = _yaml(name)
    from_yaml = []
    for job in document["jobs"].values():
        if "uses" in job:
            from_yaml.append(job["uses"])
        for step in job.get("steps", []):
            if "uses" in step:
                from_yaml.append(step["uses"])
    assert sorted(from_yaml) == sorted(ref for _, ref, _ in _uses(_text(name)))


def test_dependabot_keeps_the_action_pins_current():
    """A SHA pin without an updater would freeze the actions forever."""
    text = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert re.search(
        r'package-ecosystem:\s*"github-actions"\s*\n\s*directory:\s*"/"', text
    ), text


# ---------------------------------------------------------------------------
# SEC4 -- least-privilege token
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", WORKFLOW_NAMES)
def test_every_workflow_defaults_the_token_to_read_only(name):
    top, _ = _text_permissions(name)
    assert top == {"contents": "read"}, f"{name}: top-level permissions {top}"


def test_write_scopes_are_granted_only_to_the_jobs_that_need_them():
    granted = set()
    for name in WORKFLOW_NAMES:
        top, per_job = _text_permissions(name)
        for job, scopes in [("<workflow>", top), *per_job.items()]:
            for scope, access in (scopes or {}).items():
                if "write" in access:
                    granted.add((name, job, scope))
    assert granted == _WRITE_SCOPES


@pytest.mark.parametrize("name", WORKFLOW_NAMES)
def test_permissions_text_and_yaml_agree(name):
    """Second method for both permission checks above."""
    assert _yaml_permissions(name) == _text_permissions(name)


@pytest.mark.parametrize("name", WORKFLOW_NAMES)
def test_checkouts_drop_the_token_unless_the_job_pushes(name):
    keeping = []
    for job, lines in _jobs(_text(name)).items():
        for step in _steps(lines):
            if not re.search(r"uses:\s*actions/checkout@", step):
                continue
            drops = re.search(r"^\s*persist-credentials:\s*false\s*$", step, re.MULTILINE)
            if (name, job) in _PUSHING_JOBS:
                assert not drops, f"{name}/{job} pushes and needs its credentials"
            elif not drops:
                keeping.append(job)
    assert keeping == [], f"{name}: checkout keeps the token in {keeping}"


def test_step_parser_sees_every_checkout():
    """The step split must not lose a checkout -- count against the raw text."""
    for name in WORKFLOW_NAMES:
        text = _text(name)
        in_steps = sum(
            bool(re.search(r"uses:\s*actions/checkout@", step))
            for lines in _jobs(text).values()
            for step in _steps(lines)
        )
        assert in_steps == len(re.findall(r"uses:\s*actions/checkout@", text)), name


# ---------------------------------------------------------------------------
# SEC2 -- the dependency audit job
# ---------------------------------------------------------------------------


def test_the_dependency_audit_runs_on_changes_and_on_a_schedule():
    """New advisories arrive against an unchanged lock, hence the schedule."""
    text = _text("audit.yml")
    for trigger in ("pull_request:", "push:", "schedule:", "workflow_dispatch:"):
        assert re.search(rf"^  {trigger}", text, re.MULTILINE), trigger
    assert re.search(r"^\s*-\s*cron:\s*\"[^\"]+\"", text, re.MULTILINE)
    assert "run: python scripts/audit_dependencies.py\n" in text
    assert "--requirement .github/audit/requirements.txt" in text


def test_the_audit_covers_what_pip_would_install_for_the_gui():
    """The GUI has ranges and no lock file, so the lock says nothing about it."""
    text = _text("audit.yml")
    resolve = re.search(r"^ *python -m pip install (?P<options>.*--dry-run.*)$", text, re.MULTILINE)
    assert resolve, text
    options = resolve["options"].split()
    # Without --ignore-installed the report leaves out what pip-audit brought along.
    assert "--ignore-installed" in options
    assert options[-2:] == ["./", '"./gui[native,test]"']
    report = options[options.index("--report") + 1]
    assert f"python scripts/audit_dependencies.py --report {report}\n" in text


@pytest.mark.parametrize("tool, folder", [("pip-audit", "audit"), ("poetry", "poetry")])
def test_a_tool_of_the_workflows_is_pinned_and_kept_current(tool, folder):
    requirements = (ROOT / ".github" / folder / "requirements.txt").read_text(encoding="utf-8")
    pins = [line for line in requirements.splitlines() if _is_content(line)]
    assert len(pins) == 1 and re.fullmatch(rf"{tool}==\d+\.\d+\.\d+", pins[0]), pins
    dependabot = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    watched = re.search(
        r'package-ecosystem:\s*"pip"\s*\n\s*directories:\s*\n((?:\s*-\s*"[^"]*"\s*\n)+)', dependabot
    )
    assert watched, dependabot
    assert f"/.github/{folder}" in re.findall(r'"([^"]*)"', watched.group(1))


def test_dependabot_proposes_both_tools_in_one_pull_request():
    """Second method for the entry above, on the parsed file."""
    yaml = pytest.importorskip("yaml")
    text = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    entries = [entry for entry in yaml.safe_load(text)["updates"] if "directories" in entry]
    assert len(entries) == 1
    assert entries[0]["package-ecosystem"] == "pip"
    assert entries[0]["directories"] == ["/.github/audit", "/.github/poetry"]
    assert entries[0]["open-pull-requests-limit"] == 1
    assert [group["patterns"] for group in entries[0]["groups"].values()] == [["*"]]


# ---------------------------------------------------------------------------
# Poetry comes from PyPI
# ---------------------------------------------------------------------------

#: How a job gets Poetry, and the only way.
_INSTALL_POETRY = "python -m pip install --requirement .github/poetry/requirements.txt"

#: The jobs that run Poetry.
_POETRY_JOBS = {
    ("ci.yml", "test"),
    ("ci.yml", "lowest"),
    ("ci.yml", "programs"),
    ("ci.yml", "docs"),
    ("docs.yml", "build-and-deploy"),
    ("macos.yml", "test"),
    ("release.yml", "test"),
    ("release.yml", "build"),
}


def test_every_job_that_runs_poetry_installs_it_from_pypi_first():
    """One missing step would leave a job to the Poetry of the runner image, if any."""
    found = set()
    for name in WORKFLOW_NAMES:
        text = _text(name)
        assert not [ref for _, ref, _ in _uses(text) if "poetry" in ref.lower()], name
        for job, lines in _jobs(text).items():
            code = [re.sub(r"^(?:- )?run:\s*", "", line.strip()) for line in lines if _is_content(line)]
            runs = [index for index, line in enumerate(code) if line.startswith("poetry ")]
            if runs:
                found.add((name, job))
                assert code.count(_INSTALL_POETRY) == 1, (name, job)
                assert code.index(_INSTALL_POETRY) < runs[0], (name, job)
    assert found == _POETRY_JOBS


def test_the_poetry_jobs_agree_with_yaml():
    """Second method for the test above."""
    found = set()
    for name in WORKFLOW_NAMES:
        for job, spec in _yaml(name)["jobs"].items():
            commands = [step["run"] for step in spec.get("steps", []) if "run" in step]
            runs = [i for i, command in enumerate(commands) if re.search(r"^poetry ", command, re.MULTILINE)]
            if runs:
                found.add((name, job))
                assert [i for i, command in enumerate(commands) if command == _INSTALL_POETRY] == [0], (name, job)
    assert found == _POETRY_JOBS


def test_poetry_puts_the_environment_where_the_caches_look():
    """By default Poetry uses a folder in the user's cache directory. The caches
    would then store nothing, without a word."""
    expected = {"POETRY_VIRTUALENVS_IN_PROJECT": "true"}
    for name in sorted({name for name, _ in _POETRY_JOBS}):
        lines = _text(name).splitlines()
        assert _mapping_below(lines, lines.index("env:")) == expected, name
        assert _yaml(name)["env"] == expected, name
        for step in (step for job in _jobs(_text(name)).values() for step in _steps(job)):
            if "actions/cache@" in step:
                assert re.search(r"^\s*path:\s*\.venv\s*$", step, re.MULTILINE), name


# ---------------------------------------------------------------------------
# REL7 / F10 -- Windows and macOS
# ---------------------------------------------------------------------------


def test_windows_runs_the_floor_and_the_newest_python():
    """REL7: the maintainer and most users are not on Linux. The two ends of
    the supported range cover what differs by platform (paths, encodings,
    SQLite file locking); the middle version adds nothing there."""
    combos = _text_test_matrix(_text("ci.yml"))
    pythons = _declared_pythons()
    assert {("windows-latest", pythons[0]), ("windows-latest", pythons[-1])} <= combos


def test_macos_runs_only_when_started_by_hand():
    """GitHub often has no free macOS machine and cancels a job that waited 15
    minutes for one. A workflow that starts by itself must not need any."""
    needing = {
        name
        for name in WORKFLOW_NAMES
        if any("macos-" in line for line in _text(name).splitlines() if _is_content(line))
    }
    assert needing == {"macos.yml"}
    lines = _text("macos.yml").splitlines()
    assert _mapping_below(lines, lines.index("on:")) == {"workflow_dispatch": ""}


def test_the_macos_workflow_runs_the_suite_as_ci_does():
    """The two ends of the range again, in strict mode and without a window."""
    text = _text("macos.yml")
    pythons = _declared_pythons()
    assert _flow_list(text, "python-version") == [pythons[0], pythons[-1]]
    job = "\n".join(_jobs(text)["test"])
    for line in (
        "runs-on: macos-latest",
        "MPLBACKEND: Agg",
        'GROUNDINSIGHT_CI: "1"',
        f"run: {_INSTALL_POETRY}",
        "run: poetry install --no-interaction --with dev",
        "run: poetry run pytest",
    ):
        assert re.search(rf"^\s*{re.escape(line)}$", job, re.MULTILINE), line


def test_the_macos_workflow_agrees_with_yaml():
    """Second method for the two checks above."""
    document = _yaml("macos.yml")
    assert document[True] == {"workflow_dispatch": None}
    job, ci = document["jobs"]["test"], _yaml("ci.yml")["jobs"]["test"]
    pythons = _declared_pythons()
    assert job["runs-on"] == "macos-latest"
    assert job["strategy"]["matrix"] == {"python-version": [pythons[0], pythons[-1]]}
    assert job["env"] == ci["env"]
    commands = [step["run"] for step in job["steps"] if "run" in step]
    assert commands == [
        _INSTALL_POETRY,
        "poetry install --no-interaction --with dev",
        "poetry run pytest",
    ]
    actions = {step["uses"] for step in job["steps"] if "uses" in step}
    assert actions <= {step["uses"] for step in ci["steps"] if "uses" in step}


def _test_job() -> str:
    """
    Source of the ``test`` job of ``ci.yml``.

    Returns
    -------
    str
        The job's lines joined with newlines.
    """
    return "\n".join(_jobs(_text("ci.yml"))["test"])


def test_the_test_job_runs_the_same_way_on_every_runner():
    job = _test_job()
    # Windows would use PowerShell by default.
    assert re.search(r"^\s*shell:\s*bash\s*$", job, re.MULTILINE)
    # The Windows runners default to a GUI backend; tests that plot must not
    # depend on a display.
    assert re.search(r"^\s*MPLBACKEND:\s*Agg\s*$", job, re.MULTILINE)


def test_the_test_job_settings_agree_with_yaml():
    """Second method for the two settings above."""
    job = _yaml("ci.yml")["jobs"]["test"]
    assert job["defaults"]["run"]["shell"] == "bash"
    assert job["env"]["MPLBACKEND"] == "Agg"


def test_the_virtualenv_cache_is_not_restored_on_windows():
    """The README of snok/install-poetry reports that a restored .venv stalls
    Windows jobs."""
    caches = [step for step in _steps(_jobs(_text("ci.yml"))["test"]) if "actions/cache@" in step]
    assert len(caches) == 1
    assert re.search(r"^\s*if:\s*runner\.os\s*!=\s*'Windows'\s*$", caches[0], re.MULTILINE)


def test_coverage_is_uploaded_by_exactly_one_matrix_job():
    """upload-artifact refuses a second artifact of the same name in a run,
    and 3.14 runs on two operating systems."""
    uploads = [
        step for step in _steps(_jobs(_text("ci.yml"))["test"]) if "upload-artifact@" in step
    ]
    assert len(uploads) == 1
    condition = re.search(r"^\s*if:\s*(.+)$", uploads[0], re.MULTILINE).group(1)
    assert "matrix.os == 'ubuntu-latest'" in condition
    assert f"matrix.python-version == '{_declared_pythons()[-1]}'" in condition


# ---------------------------------------------------------------------------
# The lowest allowed versions (scripts/lowest_versions.py)
# ---------------------------------------------------------------------------

#: What the job ``lowest`` runs, in this order. A ``poetry install`` after the
#: third line would bring the versions of the lock file back.
_LOWEST_COMMANDS = [
    _INSTALL_POETRY,
    "poetry install --no-interaction --with dev",
    'python scripts/lowest_versions.py > "$RUNNER_TEMP/lowest.txt"',
    'cat "$RUNNER_TEMP/lowest.txt"',
    'poetry run python -m pip install --requirement "$RUNNER_TEMP/lowest.txt"',
    "poetry run python -m pip check",
    "poetry run pytest",
]


def test_ci_runs_the_suite_with_the_lowest_allowed_versions():
    """On the lowest Python, for which the oldest versions have wheels."""
    job = "\n".join(_jobs(_text("ci.yml"))["lowest"])
    assert re.search(r"^\s*runs-on:\s*ubuntu-latest\s*$", job, re.MULTILINE)
    assert re.findall(r"python-version:\s*[\"']?([0-9.]+)", job) == [_declared_pythons()[0]]
    positions = [job.index(command) for command in _LOWEST_COMMANDS]
    assert positions == sorted(positions)
    assert job.count("poetry install") == 1
    # Never on condition, and never allowed to fail.
    assert not re.search(r"^\s*(if|continue-on-error):", job, re.MULTILINE)
    # Restored in another job, this environment would test the wrong versions.
    assert "actions/cache" not in job


def test_the_job_with_the_lowest_versions_agrees_with_yaml():
    """Second method for the job above."""
    jobs = _yaml("ci.yml")["jobs"]
    job = jobs["lowest"]
    assert set(job) == {"name", "runs-on", "env", "steps"}
    assert job["env"] == jobs["test"]["env"]
    commands = [line for step in job["steps"] for line in step.get("run", "").splitlines()]
    assert commands == _LOWEST_COMMANDS
    with_blocks = [step["with"] for step in job["steps"] if "setup-python" in step.get("uses", "")]
    assert with_blocks == [{"python-version": _declared_pythons()[0]}]
    actions = {step["uses"] for step in job["steps"] if "uses" in step}
    assert actions <= {step["uses"] for step in jobs["test"]["steps"] if "uses" in step}


# ---------------------------------------------------------------------------
# STD11 / DOC15 -- the published site is a strict build
# ---------------------------------------------------------------------------


def test_docs_are_deployed_only_from_a_strict_build():
    deploys = [
        line
        for line in _text("docs.yml").splitlines()
        if re.match(r"^\s*run:.*\bmkdocs gh-deploy\b", line)
    ]
    assert len(deploys) == 1, deploys
    assert re.search(r"(^|\s)--strict(\s|$)", deploys[0]), deploys[0]


def test_strict_deploy_agrees_with_yaml():
    """Second method: the command of the deploy step in the parsed file."""
    steps = _yaml("docs.yml")["jobs"]["build-and-deploy"]["steps"]
    commands = [step["run"] for step in steps if "gh-deploy" in step.get("run", "")]
    assert len(commands) == 1 and "--strict" in commands[0].split()


# The merge of a pull request and the release commit right after it start two
# deploys within seconds. The second one built on the gh-pages tip it had
# checked out, the first one moved that tip, and the push of the second was a
# non-fast-forward update -- which the repository ruleset rejects on every
# branch, --force or not (release of 2026.11.1). Deploys therefore queue, and
# the command does not ask for a force push the ruleset will never grant.


def test_docs_deploys_queue_instead_of_racing():
    concurrency = _yaml("docs.yml").get("concurrency")
    assert isinstance(concurrency, dict), "docs.yml has no top-level concurrency group"
    assert concurrency.get("group"), concurrency
    assert concurrency.get("cancel-in-progress") is False, concurrency


def test_docs_deploy_queue_agrees_with_text():
    """Second method: the raw text, at top level and not inside a job."""
    text = _text("docs.yml")
    block = re.search(r"^concurrency:\n((?:[ \t]+.*\n)+)", text, re.MULTILINE)
    assert block, "no top-level 'concurrency:' block"
    assert re.search(r"^\s+cancel-in-progress:\s*false\s*$", block.group(1), re.MULTILINE)


def test_docs_deploy_does_not_ask_for_a_force_push():
    steps = _yaml("docs.yml")["jobs"]["build-and-deploy"]["steps"]
    commands = [step["run"] for step in steps if "gh-deploy" in step.get("run", "")]
    assert len(commands) == 1
    assert not {"--force", "-f"} & set(commands[0].split()), commands[0]


# ---------------------------------------------------------------------------
# CI strict mode -- a missing test dependency fails instead of skipping
# ---------------------------------------------------------------------------

#: The jobs that run the suite and therefore set GROUNDINSIGHT_CI=1.
_SUITE_JOBS = (("ci.yml", "test"), ("ci.yml", "lowest"), ("release.yml", "test"))


def test_the_suite_jobs_run_in_strict_mode():
    for name, job in _SUITE_JOBS:
        source = "\n".join(_jobs(_text(name))[job])
        assert re.search(r"^\s*GROUNDINSIGHT_CI:\s*['\"]?1['\"]?\s*$", source, re.MULTILINE), (
            f"{name}/{job} does not set GROUNDINSIGHT_CI=1"
        )


def test_strict_mode_agrees_with_yaml():
    """Second method: the job environment of the parsed documents."""
    for name, job in _SUITE_JOBS:
        assert str(_yaml(name)["jobs"][job]["env"]["GROUNDINSIGHT_CI"]) == "1", name


_INNER_TESTS = '''
import pytest


def test_needs_a_missing_module():
    pytest.importorskip("groundinsight_surely_missing_module")


def test_skips_for_another_reason():
    pytest.skip("platform specific")
'''

_INNER_MODULE_LEVEL = '''
import pytest

pytest.importorskip("groundinsight_surely_missing_module")


def test_never_collected():
    pass
'''


def _run_inner_suite(tmp_path: Path, strict: bool) -> subprocess.CompletedProcess:
    """
    Run a two-file suite under the repository's ``conftest.py``.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Empty directory for the inner suite.
    strict : bool
        Whether ``GROUNDINSIGHT_CI=1`` is set for the inner run.

    Returns
    -------
    subprocess.CompletedProcess
        The finished pytest process (text output).
    """
    conftest = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    (tmp_path / "conftest.py").write_text(conftest, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_inner.py").write_text(_INNER_TESTS, encoding="utf-8")
    (tmp_path / "test_inner_module.py").write_text(_INNER_MODULE_LEVEL, encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != "GROUNDINSIGHT_CI"}
    # A pipe on Windows is written in the ANSI code page unless told otherwise.
    env["PYTHONIOENCODING"] = "utf-8"
    if strict:
        env["GROUNDINSIGHT_CI"] = "1"
    return subprocess.run(
        # A module-level miss is a collection error in strict mode, which
        # stops a run; --continue-on-collection-errors lets one inner run
        # show the test-level case next to it.
        [sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider",
         "--continue-on-collection-errors",
         "-c", str(tmp_path / "pytest.ini"), "--rootdir", str(tmp_path), str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=300,
    )


def test_a_missing_import_is_a_skip_outside_ci(tmp_path):
    proc = _run_inner_suite(tmp_path, strict=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "3 skipped" in proc.stdout, proc.stdout


def test_a_missing_import_fails_in_ci_strict_mode(tmp_path):
    """Test-level and module-level ``importorskip`` both turn into failures;
    a skip with any other reason stays a skip."""
    proc = _run_inner_suite(tmp_path, strict=True)
    out = proc.stdout
    assert proc.returncode != 0, out
    assert "FAILED test_inner.py::test_needs_a_missing_module" in out, out
    assert "ERROR test_inner_module.py" in out, out
    assert "GROUNDINSIGHT_CI=1" in out, out
    assert re.search(r"SKIPPED \[1\] test_inner\.py:\d+: platform specific", out), out

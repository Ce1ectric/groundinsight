# tests/test_docs_terms.py
"""
The English terms of the documentation, the docstrings and the GUI.

A word-for-word translation from German is understood by nobody who does not
know the German term. The terms are those of EN 50522 and IEC 60909 and of the
literature; names in the API stay as they are.
"""

import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
#: Where the terms are read: folder and suffixes.
PLACES = (("docs", (".md", ".ipynb", ".py")), ("src", (".py",)), ("gui/groundinsight_gui", (".py",)))


def _prose(path: pathlib.Path) -> str:
    """The text of a file on one line, without comment signs; of a notebook the sources of its cells."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".ipynb":
        text = "\n".join("".join(cell["source"]) for cell in json.loads(text)["cells"])
    return re.sub(r"\s+(?:#:?\s+)?", " ", text)


@pytest.fixture(scope="module")
def texts() -> dict:
    paths = [ROOT / "README.md", ROOT / "gui" / "README.md"]
    for folder, suffixes in PLACES:
        paths += [path for path in (ROOT / folder).rglob("*")
                  if path.suffix in suffixes and ".ipynb_checkpoints" not in path.parts]
    return {path.relative_to(ROOT).as_posix(): _prose(path) for path in paths}


@pytest.mark.parametrize(("literal", "term"), [
    (r"earthing voltages?", "earth potential rise"),                            # Erdungsspannung
    (r"specific (?:earth|soil|ground) resist\w+", "soil resistivity"),          # spezifischer Erdwiderstand
    (r"watt residuals?", "active residual current"),                            # Wattreststrom
    (r"axis distances?", "axial spacing"),                                      # Achsabstand
    (r"\bthe norm\b(?! of\b)", "the standard"),                                 # Norm
])
def test_no_literal_translation(texts, literal, term):
    found = {name: match[0] for name, text in texts.items() if (match := re.search(literal, text, re.I))}
    assert not found, f"say '{term}': {found}"
    assert any(term in text for text in texts.values())


def test_double_earth_fault_is_named_as_the_term_of_en_50522(texts):
    """The documentation says cross-country fault; the other term only stands next to the standard that uses it."""
    named = [place for name, text in texts.items() if name.startswith("docs/")
             for place in re.findall(r".{0,20}double[ -]earth[ -]fault", text, re.I)]
    assert named and all("EN 50522 a double earth fault" in place for place in named), named

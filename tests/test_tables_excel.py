# tests/test_tables_excel.py
"""
Tables that go through a German Excel (IO-06, IO-08 of pass 20).

Excel with German settings writes a CSV file with semicolons, decimal commas
and WAHR/FALSCH, in UTF-8 with a byte-order mark or in the Windows code page,
without the trailing separators of rows whose last cells are empty. Such a
folder is read like the standard one, and written on request.
"""

import csv
import json

import pytest

import groundinsight as gi
from groundinsight.api import EXAMPLES, ProjectSession
from groundinsight.api.session import ProjectError
from groundinsight.io.tables import TABLE_SCHEMAS, write_tables


def _inputs(net):
    """A network's inputs as comparable JSON (without results)."""
    payload = json.loads(net.model_dump_json())
    payload.pop("results", None)
    payload.pop("paths", None)
    return payload


def _as_excel_saves(folder, encoding="utf-8-sig"):
    """Rewrite every file as a German Excel saves it: WAHR/FALSCH, short rows, blank rows at the end."""
    for path in folder.glob("*.csv"):
        with open(path, newline="", encoding="utf-8-sig") as file:
            rows = list(csv.reader(file, delimiter=";"))
        header = rows[0]
        out = [header]
        for row in rows[1:]:
            row = [{"true": "WAHR", "false": "FALSCH"}.get(cell, cell) for cell in row]
            while len(row) > 1 and row[-1] == "":
                row.pop()
            out.append(row)
        with open(path, "w", newline="", encoding=encoding) as file:
            writer = csv.writer(file, delimiter=";", lineterminator="\r\n")
            writer.writerows(out)
            if len(header) > 1:
                file.write(";" * (len(header) - 1) + "\r\n")


@pytest.mark.parametrize("example", sorted(EXAMPLES))
@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp1252"])
def test_every_example_survives_excel(example, encoding, tmp_path):
    net = EXAMPLES[example]()
    write_tables(net, tmp_path, csv_format="excel")
    direct = gi.network_from_tables(tmp_path)
    _as_excel_saves(tmp_path, encoding)
    saved = gi.network_from_tables(tmp_path)
    write_tables(net, tmp_path / "standard")
    standard = gi.network_from_tables(tmp_path / "standard")
    assert _inputs(direct) == _inputs(saved) == _inputs(standard)


def test_the_excel_files_are_what_excel_opens(tmp_path):
    written = write_tables(EXAMPLES["mv_ring"](), tmp_path, csv_format="excel")
    assert [path.name for path in written] == [f"{name}.csv" for name in TABLE_SCHEMAS]
    raw = (tmp_path / "branches.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbfname;type;from_bus;to_bus;length;") and b"\r\n" in raw
    rows = list(csv.DictReader(raw.decode("utf-8-sig").splitlines(), delimiter=";"))
    lengths = [branch.length for branch in EXAMPLES["mv_ring"]().branches.values()]
    assert [float(row["length"].replace(",", ".")) for row in rows] == lengths
    assert all("." not in row["length"] for row in rows)


def test_the_standard_files_are_unchanged(tmp_path):
    net = EXAMPLES["mv_ring"]()
    write_tables(net, tmp_path)
    for name, frame in net.to_tables().items():
        assert (tmp_path / f"{name}.csv").read_text(encoding="utf-8") == frame.write_csv()
    with pytest.raises(ValueError, match="csv_format"):
        write_tables(net, tmp_path, csv_format="xlsx")


def _edit(folder, table, change):
    path = folder / f"{table}.csv"
    path.write_bytes(change(path.read_bytes()))


def _excel_folder(tmp_path):
    write_tables(EXAMPLES["minimal"](), tmp_path, csv_format="excel")
    return tmp_path


def test_an_edited_length_with_a_decimal_comma_is_read(tmp_path):
    folder = _excel_folder(tmp_path)
    branch = next(iter(EXAMPLES["minimal"]().branches.values()))
    (folder / "branches.csv").write_bytes(
        "\ufeffname;type;from_bus;to_bus;length\r\n"
        f"K ä;{branch.type.name};{branch.from_bus};{branch.to_bus};2,4\r\n".encode())
    net = gi.network_from_tables(folder)
    assert net.branches["K ä"].length == 2.4


def test_one_column_files_have_no_separator(tmp_path):
    """``frequencies`` has one column: 16,7 is a number there, not two cells."""
    folder = _excel_folder(tmp_path)
    (folder / "frequencies.csv").write_bytes(b"\xef\xbb\xbffrequency_Hz\r\n16,7\r\n50\r\n")
    for table in ("sources", "source_values", "fault_scalings"):
        (folder / f"{table}.csv").unlink()
    assert gi.network_from_tables(folder).frequencies == [16.7, 50.0]


def test_a_formula_that_is_a_number_takes_part(tmp_path):
    """"1.2" in a formula column would become the first of February in Excel."""
    net = gi.create_network(name="n", frequencies=[50.0])
    gi.create_bus(name="B", network=net, type=gi.BusType(
        name="t", system_type="x", voltage_level=20.0, impedance_formula="1.2"))
    write_tables(net, tmp_path, csv_format="excel")
    assert ";1,2;" in (tmp_path / "bus_types.csv").read_text(encoding="utf-8-sig")
    assert gi.network_from_tables(tmp_path).buses["B"].type.impedance_formula == "1.2"


def test_mixed_decimal_separators_are_refused(tmp_path):
    """1.234 beside 2,4 is 1234 to a German spreadsheet: ask, do not guess."""
    folder = _excel_folder(tmp_path)
    (folder / "frequencies.csv").write_bytes(b"frequency_Hz\r\n16,7\r\n1.234\r\n")
    for table in ("sources", "source_values", "fault_scalings"):
        (folder / f"{table}.csv").unlink()
    with pytest.raises(ValueError, match=r"frequencies, row 2, column 'frequency_Hz': '1\.234'.*decimal comma"):
        gi.network_from_tables(folder)


def test_a_comma_in_a_standard_file_is_still_refused(tmp_path):
    net = EXAMPLES["minimal"]()
    write_tables(net, tmp_path)
    first = next(iter(net.branches.values()))
    (tmp_path / "branches.csv").write_text(
        f'name,type,from_bus,to_bus,length\nK,{first.type.name},{first.from_bus},{first.to_bus},"2,4"\n',
        encoding="utf-8")
    with pytest.raises(ValueError, match="'2,4' is not a number"):
        gi.network_from_tables(tmp_path)


def test_the_session_exports_both_formats(tmp_path):
    session = ProjectSession.from_example("mv_ring")
    written = session.export_tables(str(tmp_path / "excel"), csv_format="excel")
    assert len(written) == len(TABLE_SCHEMAS) and all(isinstance(path, str) for path in written)
    session.export_tables(str(tmp_path / "standard"))
    excel = ProjectSession.from_tables(str(tmp_path / "excel"))
    standard = ProjectSession.from_tables(str(tmp_path / "standard"))
    assert _inputs(excel.network) == _inputs(standard.network) == _inputs(session.network)
    with pytest.raises(ProjectError, match="csv_format"):
        session.export_tables(str(tmp_path / "x"), csv_format="ods")
    assert not (tmp_path / "x").exists()

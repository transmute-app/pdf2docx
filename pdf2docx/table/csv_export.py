"""Write extracted tables without leaking partial files or spreadsheet formulas."""

import csv
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata

from ..errors import checkpoint


_NUMBER = re.compile(r"[+-](?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def _csv_cell(value):
    """Keep plain signed numbers. Treat formula-like cells as spreadsheet text."""
    if not value:
        return ""
    for char in value:
        if char.isspace() or unicodedata.category(char) in {"Cc", "Cf"}:
            continue
        if char in "=+-@＝＋－＠" and not _NUMBER.fullmatch(value.strip()):
            return "'" + value
        break
    return value


def write_tables_csv(tables, destination: Path):
    """Stage a UTF-8 CSV next to the destination, separating tables by a blank row."""
    with TemporaryDirectory(dir=destination.parent) as scratch:
        staged = Path(scratch) / "tables.csv"
        with staged.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
            for index, table in enumerate(tables):
                checkpoint()
                if index:
                    writer.writerow([])
                for row in table:
                    writer.writerow(_csv_cell(value) for value in row)
        if destination.is_file():
            staged.chmod(destination.stat().st_mode & 0o777)
        checkpoint()
        staged.replace(destination)

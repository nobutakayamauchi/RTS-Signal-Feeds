"""Rebuild the exact Agensi v1.0.0 buyer archive from its five deliverable files."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


PACKAGE = Path(__file__).resolve().parent / "package"
FILES = (
    "SKILL.md",
    "references/input.md",
    "scripts/changes.py",
    "scripts/fit.py",
    "scripts/watch.py",
)


def build(output):
    # The seller archive has fixed timestamps, file order, and Unix permissions.
    inputs = [(name, (PACKAGE / name).read_bytes()) for name in FILES]
    with ZipFile(output, "w") as archive:
        for name, content in inputs:
            entry = ZipInfo(name, date_time=(2026, 12, 11, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content, compress_type=ZIP_DEFLATED, compresslevel=9)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="destination ZIP file")
    build(parser.parse_args().output)

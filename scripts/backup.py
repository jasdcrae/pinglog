"""Stream a consistent SQLite snapshot, or restore to an empty volume."""

import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path


def main():
    path = Path(os.environ["PINGLOG_DB"])
    if sys.argv[1:] == ["backup"]:
        if sys.stdout.isatty() or not path.is_file():
            raise SystemExit("Redirect backup output to a private file")
        with tempfile.TemporaryDirectory(dir=path.parent) as work:
            snapshot = Path(work) / "snapshot"
            src = sqlite3.connect(path)
            dst = sqlite3.connect(snapshot)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            with snapshot.open("rb") as stream:
                shutil.copyfileobj(stream, sys.stdout.buffer)
    elif sys.argv[1:] == ["restore"]:
        if any(path.parent.glob(path.name + "*")):
            raise SystemExit("Restore requires a new, empty volume")
        with tempfile.TemporaryDirectory(dir=path.parent) as work:
            snapshot = Path(work) / "snapshot"
            with snapshot.open("xb") as stream:
                shutil.copyfileobj(sys.stdin.buffer, stream)
            check = sqlite3.connect(snapshot)
            try:
                if check.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise SystemExit("Snapshot failed integrity check")
                if not check.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone():
                    raise SystemExit("Missing schema metadata")
            finally:
                check.close()
            os.link(snapshot, path)
    else:
        raise SystemExit("Choose backup or restore")


if __name__ == "__main__":
    main()

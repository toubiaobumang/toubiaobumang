#!/usr/bin/env python3
"""Find byte-identical duplicate files by SHA-256. Does not delete anything."""
from __future__ import annotations
import argparse
import hashlib
from collections import defaultdict
from pathlib import Path
from report_output import ReportOutput, ReportOutputError

CHUNK = 1024 * 1024


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("root")
    p.add_argument("--output", required=True)
    p.add_argument("--replace-report", action="store_true",
                   help="Replace only this tool's unchanged marked report for the same root and output path")
    args = p.parse_args()
    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        raise SystemExit(f"Root is not a directory: {root}")
    try:
        report = ReportOutput(args.output, root, "hash_duplicates.py", args.replace_report)
    except (OSError, ReportOutputError) as error:
        p.error(str(error))

    by_size = defaultdict(list)
    for path in root.rglob("*"):
        if path.is_file():
            try:
                if report.skip_report(path):
                    continue
                by_size[path.stat().st_size].append(path)
            except ReportOutputError as error:
                p.error(str(error))
            except OSError:
                pass

    groups = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash = defaultdict(list)
        for path in paths:
            try:
                by_hash[sha256(path)].append(str(path))
            except OSError:
                pass
        for digest, members in by_hash.items():
            if len(members) > 1:
                groups.append({"sha256": digest, "size_bytes": size, "files": members})

    try:
        report.write({"duplicate_groups": groups})
    except (OSError, ReportOutputError) as error:
        p.error(str(error))
    print(f"Duplicate groups: {len(groups)}; report: {report.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

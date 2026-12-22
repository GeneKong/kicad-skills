"""Group a chronological change log into one revision-page row per hardware revision."""

import argparse
from datetime import date
import json
from pathlib import Path
import re


def group(entries):
    rows = {}
    previous = None
    if not isinstance(entries, list) or not entries:
        raise ValueError("Expected a nonempty array of chronological changes")
    for item in entries:
        version = item["version"].strip()
        match = re.fullmatch(r"Rev([A-Z]+)(?:\.\d+)*(?:[ -]+Draft\s*\d+)?", version, re.I)
        if not match:
            raise ValueError(f"Unrecognized revision {version!r}")
        day = date.fromisoformat(item["date"])
        if previous and day < previous:
            raise ValueError("Supply changes in chronological order")
        previous = day
        major = "Rev" + match[1].upper()
        # 表格只占一行。小版本和草稿号单独保留在追溯索引中。
        row = rows.setdefault(major, {"revision": major, "changes": [], "sources": []})
        change = item["change"].strip()
        if not change:
            raise ValueError("Missing change description")
        if change not in row["changes"]:
            row["changes"].append(change)
        row["sources"].append(dict(version=version, date=day.isoformat(), change=change))
        row["date"] = day.isoformat()
    return list(rows.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    try:
        rows = group(json.loads(args.log.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))
    print(json.dumps(rows, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""Summarize KiCad 10 DRC JSON without merging parity, unrouted and rule findings."""

import argparse
from collections import Counter
import json


def summarize(report):
    severities = report["included_severities"]
    ignored = report["ignored_checks"]
    if not isinstance(severities, list) or not isinstance(ignored, list):
        raise ValueError("Expected severity and ignored-check arrays")
    missing = sorted({"error", "warning", "exclusion"} - set(severities))
    groups = {}
    for key in ("violations", "unconnected_items", "schematic_parity"):
        items = report[key]
        if not isinstance(items, list):
            raise ValueError(f"Expected array: {key}")
        counts = Counter((item["severity"], item["type"]) for item in items)
        groups[key] = [
            {"severity": severity, "type": rule, "count": n}
            for (severity, rule), n in sorted(counts.items())
        ]
    return {
        "source": report["source"], "version": report["kicad_version"],
        "missing_severities": missing, "ignored_checks": ignored, "groups": groups,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report")
    args = parser.parse_args()
    try:
        with open(args.report, encoding="utf-8-sig") as stream:
            summary = summarize(json.load(stream))
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2))
    if summary["missing_severities"]:
        return 2
    return int(bool(summary["ignored_checks"] or any(summary["groups"].values())))


if __name__ == "__main__":
    raise SystemExit(main())

"""Reconcile an ungrouped KiCad fitted BOM with a placement CSV for one variant."""

import argparse
import csv
import json
from math import isfinite


def rows(path, columns):
    with open(path, encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames or []
        if not set(columns).issubset(headers) or len(set(headers)) != len(headers):
            raise ValueError(f"Expected unique columns including {columns}")
        result = {}
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"Malformed row {reader.line_num}")
            ref = row[columns[0]].strip()
            if not ref or ref in result:
                raise ValueError(f"Blank or duplicate reference: {ref!r}")
            result[ref] = row
        if not result:
            raise ValueError(f"No rows for {columns[0]}")
        return result


def check(bom, positions):
    parts = rows(bom, ("Refs", "Value", "Footprint", "Qty", "DNP"))
    placed = rows(positions, ("Ref", "Val", "Package", "PosX", "PosY", "Rot", "Side"))
    for ref, item in parts.items():
        if item["Qty"] != "1" or item["DNP"].strip():
            raise ValueError(f"Expected one fitted part per row: {ref}")
    for ref, item in placed.items():
        if item["Side"] not in {"top", "bottom"} or not all(
            isfinite(float(item[k])) for k in ("PosX", "PosY", "Rot")
        ):
            raise ValueError(f"Check side and coordinates for {ref}")

    differences = []
    for ref in sorted(parts.keys() & placed.keys()):
        part, pos = parts[ref], placed[ref]
        # 坐标文件的 Package 通常省略封装库前缀。
        for key, expected, actual in (
            ("value", part["Value"], pos["Val"]),
            ("package", part["Footprint"].split(":", 1)[-1], pos["Package"]),
        ):
            if expected != actual or not expected:
                differences.append({"ref": ref, "field": key, "bom": expected, "pos": actual})
    return {
        "fitted": len(parts), "placed": len(placed),
        "bom_only": sorted(parts.keys() - placed.keys()),
        "placement_only": sorted(placed.keys() - parts.keys()),
        "differences": differences,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bom")
    parser.add_argument("positions")
    args = parser.parse_args()
    try:
        result = check(args.bom, args.positions)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return int(any(result[key] for key in ("bom_only", "placement_only", "differences")))


if __name__ == "__main__":
    raise SystemExit(main())

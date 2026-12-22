"""Read saved PCB geometry without refilling zones. Write JSON to stdout."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import shapely as sh

from copper import boundaries, inspect_copper, returns
from geometry import centerline, placement, polygon_set, routing


def analyze(data, args):
    layers = {name: [] for name in data["layers"]}
    findings = []

    def emit(code, objects, shape, level="review", **metrics):
        keys = ("layer", "kind", "uid", "ref", "net", "pin", "pad_ids")
        row = {"kind": code, "level": level,
               "objects": [{k: o[k] for k in keys if k in o} for o in objects]}
        if shape is not None and not shape.is_empty:
            row["at_mm"] = [round(v, 6) for v in shape.representative_point().coords[0]]
        row.update({name: round(float(value), 8) for name, value in metrics.items()})
        findings.append(row)

    for item in data["items"]:
        obj = item.copy()
        kind = obj["kind"]
        if kind in ("arc", "line"):
            obj["path"] = centerline(obj)
            if not obj["path"].length:
                emit("zero_length", [obj], sh.Point(obj["start"]))
                continue
            shape = obj["path"].buffer(obj["width"] / 2, quad_segs=20)
        elif kind == "via":
            shape = sh.Point(obj["at"]).buffer(obj["width"] / 2, quad_segs=24)
        else:
            if kind == "zone":
                boundaries(polygon_set(obj["outline"]), obj, "outline", emit, args)
                if not obj["filled"] or not obj["rings"]:
                    emit("missing_fill", [obj], sh.Point(obj["at"]), level="incomplete")
                    continue
            if kind == "court" and any(not sh.Polygon(p, h).is_valid for p, h in obj["rings"]):
                emit("invalid_court", [obj], sh.Point(obj["at"]), level="incomplete")
            shape = polygon_set(obj["rings"])
        if shape.is_empty:
            emit("empty_" + kind, [obj], sh.Point(obj["at"]), level="incomplete")
            continue
        obj["shape"] = shape
        layers[obj["layer"]].append(obj)

    coverage = {}
    faces = {"F.Cu": "B.Cu", "B.Cu": "F.Cu"}
    for name, objects in layers.items():
        counts = Counter(o["kind"] for o in objects)
        if name in faces:
            counts["gaps"] = placement(objects, layers.get(faces[name], []), emit)
        routing([o for o in objects if "path" in o], emit, args.angle)
        inspect_copper(objects, emit, args)
        coverage[name] = dict(counts)
    if not any(o["kind"] != "court" for group in layers.values() for o in group):
        emit("no_copper", [], None, level="incomplete")
    report = {"kicad": data["version"], "coverage": coverage, "findings": findings}
    if args.return_net:
        report["return_paths"] = returns(layers, emit, args)
    report["settings"] = {k: v for k, v in vars(args).items() if k not in ("board", "kicad_python")}
    report["counts"] = Counter(f["level"] for f in findings)
    report["by_kind"] = {level: Counter(f["kind"] for f in findings if f["level"] == level)
                         for level in report["counts"]}
    return report


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("--kicad-python", default=sys.executable, help="Python executable with KiCad 10 pcbnew")
    parser.add_argument("--angle", type=float, default=89.5, help="Acute corner threshold in degrees")
    parser.add_argument("--min-leg-mm", type=float, default=0.03)
    parser.add_argument("--step-mm", type=float, default=0.2)
    parser.add_argument("--neck-mm", type=float, help="Screen merged pours using this opening diameter")
    parser.add_argument("--return-net")
    parser.add_argument("--reference", help="Canonical inner layer name, e.g. In1.Cu")
    parser.add_argument("--limit-mm", type=float, help="Grid path review threshold")
    parser.add_argument("--grid-mm", type=float, default=0.1)
    args = parser.parse_args(argv)
    checks = [args.return_net, args.reference, args.limit_mm]
    if any(v is not None for v in checks) and not all(checks):
        parser.error("Use --return-net, --reference and --limit-mm together")
    for value in (args.min_leg_mm, args.step_mm, args.neck_mm, args.limit_mm, args.grid_mm):
        if value is not None and (not math.isfinite(value) or value <= 0):
            parser.error("Distances must be finite and positive")
    if not 0 < args.angle < 180:
        parser.error("Angle must be between 0 and 180 degrees")
    return args


def main():
    args = arguments()
    reader = Path(__file__).with_name("board_reader.py")
    try:
        digest = hashlib.sha256(args.board.read_bytes()).hexdigest()
        raw = subprocess.check_output([args.kicad_python, "-B", reader, args.board.resolve()])
        result = analyze(json.loads(raw), args)
        if digest != hashlib.sha256(args.board.read_bytes()).hexdigest():
            raise ValueError("Input changed during inspection")
    except (OSError, ValueError, subprocess.CalledProcessError, sh.errors.GEOSException) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    result["sha256"] = digest
    print(json.dumps(result, indent=2))
    if result["counts"]["incomplete"]:
        return 2
    return int(bool(result["counts"]["review"]))


if __name__ == "__main__":
    raise SystemExit(main())

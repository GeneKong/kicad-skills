"""只读筛查走线自间距、磁件下穿线及指定信号在参考层上的投影。单位 mm。"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess
import sys

import shapely as sh

from geometry import aisle, centerline, pairs, polygon_set, routing


def point(p):
    return [round(v, 6) for v in p.coords[0]]


def load_layers(data):
    layers = {name: [] for name in data["layers"]}
    for item in data["items"]:
        kind = item["kind"]
        if kind == "court":
            continue
        obj = item.copy()
        if kind in ("line", "arc"):
            obj["path"] = centerline(obj)
            obj["shape"] = obj["path"].buffer(obj["width"] / 2, quad_segs=32)
        elif kind == "via":
            obj["shape"] = sh.Point(obj["at"]).buffer(obj["width"] / 2, quad_segs=32)
        else:
            obj["shape"] = polygon_set(obj["rings"])
        layers[obj["layer"]].append(obj)
    return layers


def close_traces(objects, gap, parallel):
    # 用有限中心线距离扣除两侧半线宽，保留端点对斜线的颈口。
    routes = [o for o in objects if "path" in o and o["net"]]
    copper = sh.STRtree([o["shape"] for o in objects])
    for a, b in pairs(routes, margin=max(gap, parallel)):
        u, v = a["path"], b["path"]
        separation = u.distance(v) - (a["width"] + b["width"]) / 2
        if separation <= 1e-6 or separation >= max(gap, parallel) - 1e-6:
            continue
        same = a["net"] == b["net"]
        info = dict(layer=a["layer"], nets=[a["net"], b["net"]], ids=[a["uid"], b["uid"]],
                    gap_mm=round(separation, 6), widths_mm=[a["width"], b["width"]])
        if same and separation < gap - 1e-6:
            link = sh.shortest_line(u, v)
            # 相邻短倒角或焊盘内可能已连成实铜，剔除整条测量线均被同网铜覆盖的情况。
            connected = [objects[j]["shape"] for j in copper.query(link)
                         if objects[j]["net"] == a["net"]]
            if (link - sh.union_all(connected)).length > .0002:
                p = link.interpolate((a["width"] + separation) / 2)
                yield dict(info, kind="same_net_gap", at_mm=point(p))
        if separation >= parallel - 1e-6 or a["kind"] != "line" or b["kind"] != "line":
            continue
        if not u.length or not v.length:
            continue
        (x, y), (r, s) = u.coords
        dx, dy = (r-x)/u.length, (s-y)/u.length
        projection = sorted((i-x)*dx + (j-y)*dy for i, j in v.coords)
        if abs(projection[1] - projection[0] - v.length) > 1e-9:
            continue
        start, end = max(0, projection[0]), min(u.length, projection[1])
        if end - start > 1e-6:
            yield dict(info, kind="parallel", at_mm=point(u.interpolate((start+end)/2)),
                       same_net=same, parallel_mm=round(end-start, 6))


def acute_joints(objects):
    # 线中接入的支路也要看两侧夹角，焊盘内的候选再用合并铜边判读。
    joints = []

    def record(code, traces, where, **metrics):
        if code == "acute_joint":
            joints.append(dict(kind=code, layer=traces[0]["layer"], at_mm=point(where),
                               nets=sorted({t["net"] for t in traces}), ids=[t["uid"] for t in traces],
                               angle_deg=round(metrics["angle_deg"], 5)))

    routing([t for t in objects if "path" in t and t["path"].length], record, 89.5)
    return joints


def magnetic(objects):
    pads = defaultdict(list)
    for obj in objects:
        if obj["kind"] == "pad" and obj["mounted"] and re.fullmatch(r"(L|FB)\d+", obj["ref"], re.I):
            pads[obj["owner"]].append(obj)
    for pins in pads.values():
        if len(pins) != 2:
            continue
        gap = aisle(*pins)
        if gap is None:
            continue
        for t in objects:
            if t["kind"] not in ("line", "arc", "via") or t["net"] in {p["net"] for p in pins}:
                continue
            cut = gap & t["shape"]
            if cut.area > 1e-7:
                yield dict(kind="magnetic_gap", ref=pins[0]["ref"], net=t["net"], layer=t["layer"],
                           ids=[pins[0]["owner"], t["uid"]], at_mm=point(cut.representative_point()),
                           area_mm2=round(cut.area, 7))


def reference(routes, adjacent, layer):
    """仅按保存的填充区统计中心线投影。相邻层信号单列，不能把它当作参考面。"""
    planes = defaultdict(list)
    for obj in adjacent:
        if obj["kind"] == "zone" and obj["net"]:
            planes[obj["net"]].append(obj["shape"])
    paths = [t["path"] for t in routes]
    length = sum(p.length for p in paths)
    covered = {}
    edges = set()
    for net, shapes in planes.items():
        plane = sh.union_all(shapes)
        overlap = sum((p & plane).length for p in paths)
        if overlap > 1e-6:
            covered[net] = round(overlap, 6)
            for p in paths:
                for q in sh.get_parts(p & plane.boundary):
                    if q.geom_type == "Point" and not q.is_empty:
                        edges.add(tuple(point(q)))
    union = sh.union_all([s for group in planes.values() for s in group])
    blank = sum((p - union).length for p in paths)
    crosses = set()
    for a, b in pairs(routes, [o for o in adjacent if "path" in o], key="path"):
        if a["net"] != b["net"]:
            for q in sh.get_parts(a["path"] & b["path"]):
                if not q.is_empty:
                    crosses.add((b["net"], *point(q.representative_point())))
    return dict(reference_layer=layer, length_mm=round(length, 6), zone_mm=covered,
                outside_zones_mm=round(blank, 6), boundary_hits=len(edges),
                boundary_xy_mm=sorted(edges), projected_tracks=sorted(crosses))


def analyze(data, gap, parallel, signals, refs):
    layers = load_layers(data)
    findings, incomplete, profiles = [], [], []
    coverage = {}
    for name, objects in layers.items():
        coverage[name] = Counter(o["kind"] for o in objects)
        for o in objects:
            if o["shape"].is_empty or ("path" in o and not o["path"].length) or (
                    o["kind"] == "zone" and not o["filled"]):
                incomplete.append([name, o["kind"], o["uid"]])
        findings.extend(close_traces(objects, gap, parallel))
        findings.extend(magnetic(objects))
        findings.extend(acute_joints(objects))
        groups = defaultdict(list)
        for obj in objects:
            if "path" in obj and signals and signals.search(obj["net"]):
                groups[obj["net"]].append(obj)
        for net, traces in sorted(groups.items()):
            dest = refs.get(name)
            if not dest or dest == name or not any(o["kind"] == "zone" for o in layers.get(dest, [])):
                incomplete.append([name, net, "missing reference plane"])
                continue
            profiles.append(dict(net=net, layer=name, **reference(traces, layers[dest], dest)))
    if signals and not profiles:
        incomplete.append(["no signal projections"])
    if not any("path" in o for group in layers.values() for o in group):
        incomplete.append(["no tracks"])
    return dict(coverage=coverage, incomplete=incomplete, profiles=profiles, findings=findings,
                counts=Counter(f["kind"] for f in findings))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("--kicad-python", default=sys.executable)
    parser.add_argument("--gap-mm", type=float, required=True, help="同网缝隙复核阈值")
    parser.add_argument("--parallel-mm", type=float, default=0, help="平行段净间距筛选，0 关闭")
    parser.add_argument("--signals", help="针对完整网名的正则表达式")
    parser.add_argument("--reference", action="append", default=[], help="走线层=参考层，可重复")
    a = parser.parse_args()
    if not math.isfinite(a.gap_mm) or a.gap_mm <= 0 or not math.isfinite(a.parallel_mm) or a.parallel_mm < 0:
        parser.error("Invalid spacing")
    try:
        refs = dict(entry.split("=") for entry in a.reference)
        signals = re.compile(a.signals) if a.signals else None
        path = a.board.resolve()
        digest = sha256(path.read_bytes()).hexdigest()
        reader = Path(__file__).with_name("board_reader.py")
        data = json.loads(subprocess.check_output([a.kicad_python, "-B", reader, path]))
        result = analyze(data, a.gap_mm, a.parallel_mm, signals, refs)
        if digest != sha256(path.read_bytes()).hexdigest():
            raise ValueError("Input changed during inspection")
    except (OSError, ValueError, re.error, subprocess.CalledProcessError, sh.errors.GEOSException) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    result.update(board=str(path), sha256=digest, kicad=data["version"], gap_mm=a.gap_mm,
                  parallel_mm=a.parallel_mm, signals=a.signals, reference=refs)
    print(json.dumps(result, indent=2))
    if result["incomplete"]:
        return 2
    return int(any(f["kind"] != "parallel" for f in result["findings"]))


if __name__ == "__main__":
    raise SystemExit(main())

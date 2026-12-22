"""KiCad 10 只读复核同网构件、合并后的铜缝、阻焊桥及邻近开窗。坐标为板内 mm。"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess
import sys

import numpy as np
import shapely as sh

from geometry import centerline, pairs, polygon_set


def throats(copper, limit):
    """同网实铜外轮廓和孔边相向的局部极小值。平行长缝可在两端各有测点。"""
    rings = [np.asarray(r.coords)[:-1] for p in sh.get_parts(sh.orient_polygons(copper))
             for r in (p.exterior, *p.interiors)]
    a = np.vstack(rings)
    back = np.vstack([np.roll(r, 1, axis=0) for r in rings]) - a
    edge = np.vstack([np.roll(r, -1, axis=0) for r in rings]) - a
    index = sh.STRtree(sh.linestrings(np.stack((a, a + edge), axis=1)))

    def dot(x, y):
        return np.einsum("ij,ij->i", x, y)

    def cross(x, y):
        return x[:, 0]*y[:, 1] - x[:, 1]*y[:, 0]

    def faces(i, w):
        # 铜在有向边左侧。测量向量指向铜外，沿两条相邻边移动都不应更近。
        return (dot(w, edge[i]) <= 1e-12) & (dot(w, back[i]) <= 1e-12) & (cross(edge[i], w) <= 1e-12)

    sh.prepare(copper)
    for offset in range(0, len(a), 5000):
        x, y = a[offset:offset+5000].T
        i, j = index.query(sh.box(x-limit, y-limit, x+limit, y+limit))
        i += offset
        v = edge[j]
        t = dot(a[i]-a[j], v) / np.maximum(dot(v, v), 1e-30)
        # 等长平行槽的端点连线可能恰好沿着封口，补查重叠区中点。
        parallel = (dot(edge[i], v) < 0) & (np.abs(cross(edge[i], v)) < 1e-15)
        u, v_id = i[parallel], j[parallel]
        high = t[parallel]
        low = high + dot(edge[u], edge[v_id]) / np.maximum(dot(edge[v_id], edge[v_id]), 1e-30)
        left, right = np.maximum(0, low), np.minimum(1, high)
        valid = (right > left) & (cross(edge[v_id], a[u]-a[v_id]) < 0)
        for m, n, center in zip(u[valid], v_id[valid], (left[valid]+right[valid])/2):
            p = sh.Point(a[n] + center*edge[n])
            link = sh.shortest_line(p, sh.LineString([a[m], a[m]+edge[m]]))
            if .00005 < link.length < limit-1e-9 and (copper & link).length < .00005:
                yield link
        # 边的终点归入下一条边，避免重复。负投影仍需复核端点对端点。
        valid = t < 1 - 1e-9
        i, j, t = i[valid], j[valid], t[valid]
        w = a[j] + edge[j]*np.maximum(t, 0)[:, None] - a[i]
        d = np.sqrt(dot(w, w))
        take = ((d > .00005) & (d < limit - 1e-9) & faces(i, w) &
                ((t > 1e-9) | faces(j, -w)) & (cross(edge[j], w) >= -1e-12))
        for origin, arm in zip(a[i[take]], w[take]):
            line = sh.LineString([origin, origin+arm])
            if (copper & line).length < .00005:
                yield line


def shape(obj):
    kind = obj["kind"]
    if kind in ("line", "arc"):
        return centerline(obj).buffer(obj["width"]/2, quad_segs=160)
    if kind in ("via", "npth"):
        return sh.Point(obj["at"]).buffer(obj["width"]/2, quad_segs=160)
    return polygon_set(obj["rings"])


def analyze(data, gap, mask_gap):
    layers = {layer: [] for layer in data["layers"]}
    missing = list(data.get("incomplete", []))
    for item in data["items"]:
        if item["kind"] == "court":
            continue
        copper = shape(item)
        if copper.is_empty or (item["kind"] == "zone" and not item["filled"]):
            missing.append([item["layer"], item["uid"], "empty copper or fill"])
            continue
        layers[item["layer"]].append(dict(item, shape=copper))

    hits, coverage, joined = [], {}, []
    for layer, objects in layers.items():
        def mark(kind, link, involved):
            p = link.interpolate(.5, normalized=True)
            hits.append(dict(kind=kind, layer=layer, gap_mm=round(link.length, 7),
                             at_mm=[round(p.x, 6), round(p.y, 6)],
                             objects=[{k: o[k] for k in ("uid", "kind", "ref", "pin", "net") if k in o}
                                      for o in involved]))

        nets = defaultdict(list)
        masks = []
        for obj in objects:
            if obj["net"]:
                nets[obj["net"]].append(obj)
            if "mask_margin" in obj:
                opening = obj["shape"].buffer(obj["mask_margin"], quad_segs=160)
                if opening.is_empty:
                    missing.append([layer, obj["uid"], "empty mask opening"])
                else:
                    masks.append(dict(obj, shape=opening))
        coverage[layer] = dict(Counter(o["kind"] for o in objects), openings=len(masks))
        objects = [o for o in objects if o["kind"] != "npth"]

        for group in nets.values():
            shapes = [o["shape"] for o in group]
            merged = sh.union_all(shapes)
            index = sh.STRtree(shapes)
            for a, b in pairs(group, margin=gap):
                distance = a["shape"].distance(b["shape"])
                if .00005 < distance < gap - 1e-9:
                    link = sh.shortest_line(a["shape"], b["shape"])
                    if (link - merged).length > .00005:
                        mark("object_gap", link, [a, b])
            # 一块铜内部也能存在窄缝。同一对对象可同时触发两种筛查。
            seen = set()
            for link in throats(merged, gap):
                key = tuple(np.round(link.centroid.coords[0], 4))
                if key in seen:
                    continue
                seen.add(key)
                ids = {i for p in link.coords for i in index.query(sh.Point(p), predicate="dwithin", distance=.00002)}
                mark("merged_gap", link, [group[i] for i in sorted(ids)])

        for a, b in pairs(masks, margin=mask_gap):
            link = sh.shortest_line(a["shape"], b["shape"])
            # 同封装同脚的相交子焊盘共享开窗。分离的同脚开窗仍须检查桥宽。
            if (a.get("owner") and a.get("pin") and a["owner"] == b.get("owner")
                    and a["pin"] == b.get("pin") and a["net"] == b["net"]
                    and a["shape"].intersection(b["shape"]).area > 0
                    and shape(a).intersection(shape(b)).area > 0):
                joined.append([layer, a["uid"], b["uid"]])
                continue
            if link.length < mask_gap - 1e-9:
                mark("mask_bridge", link, [a, b])
        for opening, other in pairs(masks, objects, margin=mask_gap):
            if opening["uid"] == other["uid"]:
                continue
            if other["kind"] != "via" and opening["net"] == other["net"] and other["net"]:
                continue
            link = sh.shortest_line(opening["shape"], other["shape"])
            if link.length < mask_gap - 1e-9:
                mark("mask_via" if other["kind"] == "via" else "mask_other_copper", link, [opening, other])
    if not any(layers.values()):
        missing.append(["no copper"])
    return dict(coverage=coverage, incomplete=missing, compound_openings=joined,
                counts=Counter(h["kind"] for h in hits), findings=hits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("--kicad-python", default=sys.executable)
    parser.add_argument("--gap-mm", type=float, required=True)
    parser.add_argument("--mask-mm", type=float, required=True)
    args = parser.parse_args()
    if not all(math.isfinite(v) and v > .00005 for v in (args.gap_mm, args.mask_mm)):
        parser.error("Thresholds must exceed geometry tolerance")
    try:
        path = args.board.resolve()
        digest = sha256(path.read_bytes()).hexdigest()
        reader = Path(__file__).with_name("board_reader.py")
        data = json.loads(subprocess.check_output([args.kicad_python, "-B", reader, path, "--clearance"]))
        result = analyze(data, args.gap_mm, args.mask_mm)
        if digest != sha256(path.read_bytes()).hexdigest():
            raise ValueError("Input changed during inspection")
    except (OSError, ValueError, subprocess.CalledProcessError, sh.errors.GEOSException) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    result.update(sha256=digest, kicad=data["version"], gap_mm=args.gap_mm, mask_mm=args.mask_mm)
    print(json.dumps(result, indent=2))
    return 2 if result["incomplete"] else int(bool(result["findings"]))


if __name__ == "__main__":
    raise SystemExit(main())

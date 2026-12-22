"""Inspect polygon boundaries and estimate direct paths to a reference pour."""

from collections import defaultdict

import numpy as np
import shapely as sh
from shapely.geometry.polygon import orient


def boundaries(shape, label, stage, emit, args):
    for face in sh.get_parts(shape):
        if face.geom_type != "Polygon":
            continue
        face = orient(face)
        for ring in (face.exterior, *face.interiors):
            xy = np.asarray(ring.coords)[:-1]
            delta = np.roll(xy, -1, axis=0) - xy
            length = np.linalg.norm(delta, axis=1)
            heading = np.arctan2(delta[:, 1], delta[:, 0])
            turns = (np.degrees(heading - np.roll(heading, 1)) + 180) % 360 - 180
            legs = np.minimum(length, np.roll(length, 1))
            # 外环与孔的绕向相反，正转角始终指向铜的凸角。
            for i in np.flatnonzero((legs >= args.min_leg_mm) & (abs(turns) > 180 - args.angle)):
                kind = "tip" if turns[i] > 0 else "notch"
                emit(stage + "_" + kind, [label], sh.Point(xy[i]), angle_deg=180 - abs(turns[i]))
            following = np.roll(turns, -1)
            stairs = ((turns * following < 0) & (length < args.step_mm) &
                      (np.minimum(abs(turns), abs(following)) >= 30))
            for i in np.flatnonzero(stairs):
                # 合并曲面时可能出现纳米级短边。保留原始测量，按筛查下限分组。
                level = "info" if length[i] < args.min_leg_mm else "review"
                emit(stage + "_step", [label], sh.Point(xy[i]), level=level, length_mm=length[i])
            if stage == "outline":
                peaks = (turns > 30) & (np.roll(turns, 1) < -10) & (following < -10)
                for i in np.flatnonzero(peaks):
                    base = sh.LineString([xy[i - 1], xy[(i + 1) % len(xy)]])
                    height = base.distance(sh.Point(xy[i]))
                    if args.min_leg_mm <= height < args.step_mm and base.length < 3 * args.step_mm:
                        emit("outline_spur", [label], sh.Point(xy[i]), height_mm=height)


def inspect_copper(objects, emit, args):
    grouped = defaultdict(list)
    for item in objects:
        if item["kind"] != "court":
            # 未分配网络的铜件彼此独立，不能合并成虚构的公共网络。
            grouped[item["net"], "" if item["net"] else item["uid"]].append(item)
    for (net, _), parts in grouped.items():
        label = dict(layer=parts[0]["layer"], kind="merged", net=net)
        merged = sh.union_all([o["shape"] for o in parts])
        boundaries(merged, label, "copper", emit, args)
        if not args.neck_mm or not any(o["kind"] == "zone" for o in parts):
            continue
        # 开运算剥离狭窄区域。按剩余宽铜的连通块数区分桥接和悬伸候选。
        radius = args.neck_mm / 2
        for face in sh.get_parts(merged):
            wide = face.buffer(-radius)
            if wide.is_empty:
                emit("thin_region", [label], face, area_mm2=face.area)
                continue
            cores = [part.buffer(radius) for part in sh.get_parts(wide)]
            for strip in sh.get_parts(face - sh.union_all(cores).buffer(0.001)):
                x, y, u, v = strip.bounds
                if max(u - x, v - y) < args.neck_mm or strip.area < 0.1 * radius**2:
                    continue
                touches = sum(part.distance(strip) < 0.002 for part in cores)
                emit("neck" if touches > 1 else "extension", [label], strip,
                     area_mm2=strip.area, adjacent_cores=touches)


def walk(face, points, grid):
    """四邻域多源最短路。独立处理每块铜，避免网格把相邻孤岛接通。"""
    x, y, u, v = face.bounds
    nx, ny = int((u - x) / grid) + 1, int((v - y) / grid) + 1
    if nx * ny > 4_000_000:
        raise ValueError("Increase --grid-mm for this copper extent")
    xs, ys = x + np.arange(nx) * grid, y + np.arange(ny) * grid
    mask = sh.intersects_xy(face, xs[None, :], ys[:, None])
    # 四周补零，可用一维索引扩展而不会绕到下一行。
    todo = np.pad(mask, 1).ravel()
    stride = nx + 2
    sh.prepare(face)
    seeds = []
    for p in points:
        j, i = round((p.y - y) / grid), round((p.x - x) / grid)
        if (0 <= i < nx and 0 <= j < ny and mask[j, i]
                and face.covers(sh.LineString([p, (xs[i], ys[j])]))):
            seeds.append((j + 1) * stride + i + 1)
    frontier = np.unique(seeds).astype(int)
    if not frontier.size:
        raise ValueError("No anchor fits grid")
    offsets = np.array([1, -1, stride, -stride])
    # 对每条网格边验证整段覆铜。仅查端点会跨过比步长更窄的槽。
    allowed = np.zeros((todo.size, 4), dtype=bool)
    for axis, shift in ((0, 1), (2, stride)):
        edges = np.flatnonzero(todo[:-shift] & todo[shift:])
        for offset in range(0, edges.size, 32768):
            ids = edges[offset:offset + 32768]
            rows, cols = np.divmod(np.column_stack((ids, ids + shift)), stride)
            lines = sh.linestrings(np.stack((xs[cols - 1], ys[rows - 1]), axis=2))
            ok = sh.covers(face, lines)
            allowed[ids, axis] = allowed[ids + shift, axis + 1] = ok
    steps = -1
    while frontier.size:
        steps += 1
        last = int(frontier[0])
        todo[frontier] = False
        adjacent = (frontier[:, None] + offsets)[allowed[frontier]]
        frontier = np.unique(adjacent[todo[adjacent]])
    j, i = divmod(last, stride)
    return sh.Point(xs[i - 1], ys[j - 1]), steps * grid, int(todo.sum())


def returns(layers, emit, args):
    net, ref = args.return_net, args.reference
    reference = dict(layer=ref, net=net, kind="reference")
    planes = [item["shape"] for item in layers.get(ref, [])
              if item["kind"] == "zone" and item["net"] == net]
    if not planes or ref in ("F.Cu", "B.Cu"):
        emit("missing_reference_fill", [reference], None, level="incomplete")
        return {}
    parts = list(sh.get_parts(sh.union_all(planes)))
    plane = max(parts, key=lambda p: p.area)
    if len(parts) > 1:
        emit("split_reference", [reference], plane, level="incomplete", regions=len(parts))
    # 孔必须在参考层和待查面都有有效铜环，且参考层铜环与主填充相交。
    landing = {o["uid"] for o in layers[ref] if o.get("barrel") and o["net"] == net
               and (o["shape"] & plane).area > 1e-7}
    stats = {}
    for side in ("F.Cu", "B.Cu"):
        label = dict(layer=side, kind="surface", net=net)
        objects = [o for o in layers.get(side, []) if o.get("net") == net]
        anchors = [sh.Point(o["at"]) for o in objects if o["uid"] in landing]
        surface = sh.union_all([o["shape"] for o in objects])
        stats[side] = {"anchors": len(anchors), "regions": [], "area_mm2": round(surface.area, 5)}
        if surface.is_empty:
            emit("no_surface_copper", [label], None, level="incomplete")
        for face in sh.get_parts(surface):
            pins = [p for p in anchors if face.covers(p)]
            entry = {"area_mm2": round(face.area, 5), "anchors": len(pins)}
            stats[side]["regions"].append(entry)
            if not pins:
                emit("no_direct_anchor", [label], face, area_mm2=face.area)
                continue
            if len(pins) == 1:
                emit("single_anchor", [label], pins[0], area_mm2=face.area)
            try:
                point, distance, missed = walk(face, pins, args.grid_mm)
            except ValueError:
                emit("grid_unresolved", [label], face, level="incomplete")
                continue
            entry.update(longest_grid_mm=round(distance, 5), unreached_cells=missed)
            if missed:
                emit("grid_unreached", [label], face, level="incomplete", cells=missed)
            if distance >= args.limit_mm:
                emit("long_grid_path", [label], point, length_mm=distance)
    return stats

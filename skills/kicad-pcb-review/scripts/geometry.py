"""Geometric primitives for saved PCB features. All distances are in mm."""

from collections import defaultdict
import math

from shapely import LineString, Point, Polygon, STRtree, box, union_all
from shapely.affinity import rotate


ARC_ERROR = 0.0001


def polygon_set(rings):
    shapes = []
    for shell, holes in rings:
        if len(shell) < 3:
            raise ValueError("Incomplete polygon")
        face = Polygon(shell, holes)
        # 填充区可能用重合边把孔与外环相连，先恢复为独立环。
        shapes.append(face if face.is_valid else face.buffer(0))
    return union_all(shapes)


def arc_span(item):
    x, y = item["center"]

    def angle(point):
        return math.atan2(point[1] - y, point[0] - x)

    start = angle(item["start"])
    delta = (angle(item["end"]) - start) % math.tau or math.tau
    if (angle(item["mid"]) - start) % math.tau > delta:
        delta -= math.tau
    return start, delta, math.dist((x, y), item["start"])


def centerline(item):
    a, b = item["start"], item["end"]
    if item["kind"] == "line":
        return LineString([a, b])
    start, delta, radius = arc_span(item)
    if not radius:
        raise ValueError("Zero radius")
    # 用弦高限制角步长。保留原端点，避免离散误差断开相邻线段。
    step = 4 * math.asin(math.sqrt(min(1, ARC_ERROR / (2 * radius))))
    count = max(4, math.ceil(abs(delta) / step))
    x, y = item["center"]
    angles = (start + delta * i / count for i in range(1, count))
    return LineString([a, *((x + radius * math.cos(t), y + radius * math.sin(t)) for t in angles), b])


def common_arc(first, second):
    """同圆交叠按角区间计算，避免两条弧的采样点不重合。"""
    if first["kind"] != "arc" or second["kind"] != "arc":
        return None
    a, da, r = arc_span(first)
    b, db, s = arc_span(second)
    if abs(r - s) > 1e-5 or math.dist(first["center"], second["center"]) > 1e-5:
        return None
    a, b = min(a, a + da) % math.tau, min(b, b + db) % math.tau
    total = 0
    sample = None
    for shift in (-math.tau, 0, math.tau):
        lo, hi = max(a, b + shift), min(a + abs(da), b + shift + abs(db))
        if hi > lo:
            total += hi - lo
            t = (lo + hi) / 2
            x, y = first["center"]
            sample = Point(x + r * math.cos(t), y + r * math.sin(t))
    return r * total, sample


def aisle(first, second):
    # 按两个焊盘中心建立局部坐标系，避免旋转封装使用全局包围框。
    a, b = first["at"], second["at"]
    angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
    _, y1, left, y2 = rotate(first["shape"], -angle, origin=a).bounds
    right, y3, _, y4 = rotate(second["shape"], -angle, origin=a).bounds
    if left < right:
        return rotate(box(left, min(y1, y3), right, max(y2, y4)), angle, origin=a)


def pairs(items, other=None, key="shape", margin=0):
    targets = other if other is not None else items
    tree = STRtree([obj[key] for obj in targets])
    for i, item in enumerate(items):
        shape = item[key]
        x, y, u, v = shape.bounds
        search = box(x - margin, y - margin, u + margin, v + margin) if margin else shape
        for j in tree.query(search):
            if other is not None or i < j:
                yield item, targets[j]


def placement(objects, opposite, emit):
    courts = {o["owner"]: o for o in objects if o["kind"] == "court"}
    pads = [o for o in objects if o["kind"] == "pad"]
    by_owner = defaultdict(list)
    for pad in pads:
        owner = pad["owner"]
        by_owner[owner].append(pad)
        if owner in courts:
            excess = pad["shape"] - courts[owner]["shape"]
            if excess.area > 1e-7:
                emit("pad_outside_court", [pad], excess, area_mm2=excess.area)

    for code, left, right in (
        ("court_overlap", list(courts.values()), None),
        ("pad_overlap", pads, None),
        ("foreign_pad_in_court", pads, list(courts.values())),
    ):
        for a, b in pairs(left, right):
            if a["owner"] == b["owner"]:
                continue
            overlap = a["shape"] & b["shape"]
            if overlap.area > 1e-7:
                emit(code, [a, b], overlap, area_mm2=overlap.area)

    gaps = []
    for owner, group in by_owner.items():
        if len(group) != 2 or not group[0]["mounted"]:
            continue
        area = aisle(*group)
        if area is not None:
            gaps.append(dict(group[0], shape=area, uid=owner, kind="gap", pin="",
                             net="", pad_ids=[p["uid"] for p in group]))
    for projection, features in ((False, objects), (True, opposite)):
        copper = [o for o in features if o["kind"] != "court"]
        for gap, obj in pairs(gaps, copper):
            if obj["uid"] in gap["pad_ids"]:
                continue
            overlap = gap["shape"] & obj["shape"]
            if overlap.area > 1e-7:
                emit("gap_projection" if projection else "gap_intrusion", [gap, obj],
                     overlap, area_mm2=overlap.area, level="info" if projection else "review")
    return len(gaps)


def routing(routes, emit, angle_limit):
    nodes = defaultdict(dict)

    def register(point, route, neighbors):
        # 只记录来向。相同方向的重复线不会伪造四向节点。
        for q in neighbors:
            if q != point:
                angle = math.atan2(q[1] - point[1], q[0] - point[0])
                nodes[point][round(angle % math.tau, 7)] = route

    for route in routes:
        coords = route["path"].coords
        for p, q in ((coords[0], coords[1]), (coords[-1], coords[-2])):
            if route["kind"] == "arc":
                # 弧端取朝向弧内的切线，避免首段弦线低估直角。
                cx, cy = route["center"]
                dx, dy = cy - p[1], p[0] - cx
                sign = 1 if dx * (q[0] - p[0]) + dy * (q[1] - p[1]) > 0 else -1
                q = (p[0] + sign * dx, p[1] + sign * dy)
            register(p, route, [q])

    for a, b in pairs(routes, key="path", margin=2 * ARC_ERROR):
        u, v = a["path"], b["path"]
        contact = u & v
        circular = common_arc(a, b)
        length, where = circular if circular is not None else (contact.length, contact)
        if length > 1e-6:
            same = max(u.length, v.length) - length <= 1e-6
            emit("duplicate" if same else "overlap", [a, b], where, length_mm=length)
        elif circular is None and u.crosses(v):
            emit("crossing", [a, b], contact)
        elif not contact.is_empty and a["net"] != b["net"]:
            emit("different_net_touch", [a, b], contact)
        if contact.geom_type == "Point" and not contact.is_empty:
            # 支线接入未打断的主线时，补记主线在交点的两侧方向。
            point = contact.coords[0]
            if point in nodes:
                for route in (a, b):
                    path = route["path"]
                    distance = path.project(contact)
                    if 0 < distance < path.length:
                        step = min(0.001, distance, path.length - distance)
                        register(point, route, [path.interpolate(distance + d).coords[0] for d in (-step, step)])

    for point, rays in nodes.items():
        if len(rays) < 2:
            continue
        angles = sorted(rays)
        spread = math.degrees(min(b - a for a, b in zip(angles, angles[1:] + [angles[0] + math.tau])))
        objects = list({r["uid"]: r for r in rays.values()}.values())
        if len(rays) >= 4:
            emit("multiway", objects, Point(point), rays=len(rays))
        if spread < angle_limit:
            emit("acute_joint", objects, Point(point), angle_deg=spread)

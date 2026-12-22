"""Review embedded symbol bodies and visible pin stems in a KiCad hierarchy."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

import sexpdata as sx
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from shapely import LineString, STRtree, box

from check_sheets import children, load, one, point


def value(node, tag, default=None):
    item = one(node, tag)
    return item[1] if len(item) > 1 else default


def transform(symbol):
    _, x, y, angle = one(symbol, "at")
    mirror = str(value(symbol, "mirror", ""))
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def project(p):
        # 旋转后沿图纸轴镜像。库坐标 Y 向上，图纸坐标 Y 向下。
        u, v = p
        u, v = c * u - s * v, s * u + c * v
        if mirror == "x":
            v = -v
        if mirror == "y":
            u = -u
        return round(x + u, 6), round(y - v, 6)

    return project


def arc_extrema(a, m, b):
    """包含弧段所经过的轴向极值，兼容跨越零度的长弧。"""
    yield from (a, m, b)
    u, v = m[0] - a[0], m[1] - a[1]
    w, z = b[0] - a[0], b[1] - a[1]
    d = 2 * (u * z - w * v)
    if abs(d) < 1e-12:
        return
    r, t = u * u + v * v, w * w + z * z
    x, y = a[0] + (z * r - v * t) / d, a[1] + (u * t - w * r) / d
    radius = math.dist(a, (x, y))
    start = math.atan2(a[1] - y, a[0] - x)
    sign = 1 if d > 0 else -1
    sweep = (sign * (math.atan2(b[1] - y, b[0] - x) - start)) % math.tau
    for i in range(4):
        angle = i * math.pi / 2
        if (sign * (angle - start)) % math.tau <= sweep:
            yield x + radius * math.cos(angle), y + radius * math.sin(angle)


def geometry(lib, symbol, unit=None):
    project = transform(symbol)
    unit = int(unit if unit is not None else value(symbol, "unit", 1))
    style = int(value(symbol, "body_style", value(symbol, "convert", 1)))
    points, pins = [], []
    for block in children(lib, "symbol"):
        _, n, variant = str(block[1]).rsplit("_", 2)
        if int(n) not in (0, unit) or int(variant) not in (0, style):
            continue
        for rect in children(block, "rectangle"):
            points.extend(point(one(rect, tag)) for tag in ("start", "end"))
        for kind in ("polyline", "bezier"):
            for line in children(block, kind):
                points.extend(point(p) for p in children(one(line, "pts"), "xy"))
        for circle in children(block, "circle"):
            x, y = point(one(circle, "center"))
            r = value(circle, "radius")
            points.extend([(x - r, y - r), (x + r, y + r)])
        for arc in children(block, "arc"):
            points.extend(arc_extrema(*(point(one(arc, tag)) for tag in ("start", "mid", "end"))))
        for pin in children(block, "pin"):
            length = value(pin, "length")
            if length <= 0 or str(value(pin, "hide")) == "yes" or sx.Symbol("hide") in pin:
                continue
            _, x, y, angle = one(pin, "at")
            angle = math.radians(angle)
            inner = x + length * math.cos(angle), y + length * math.sin(angle)
            pins.append((value(pin, "number"), LineString([project((x, y)), project(inner)])))
    if not points:
        return None, pins
    xs, ys = zip(*(project(p) for p in points))
    return box(min(xs), min(ys), max(xs), max(ys)), pins


def instance(symbol, path):
    refs = {(value(entry, "reference"), value(entry, "unit")) for project in children(one(symbol, "instances"), "project")
            for entry in children(project, "path") if str(entry[1]).strip("/") == path}
    if len(refs) == 1:
        return refs.pop()
    if len(refs) > 1:
        raise ValueError("Conflicting symbol instances")
    return next((p[2] for p in children(symbol, "property") if p[1] == "Reference"), "?"), None


def paper_size(doc):
    paper = one(doc, "paper")
    sizes = {"A0": (1189, 841), "A1": (841, 594), "A2": (594, 420),
             "A3": (420, 297), "A4": (297, 210), "A5": (210, 148),
             "Letter": (279.4, 215.9), "Legal": (355.6, 215.9)}
    if not paper:
        return None
    if paper[1] == "User":
        return tuple(map(float, paper[2:4]))
    size = sizes.get(paper[1])
    return size[::-1] if size and sx.Symbol("portrait") in paper else size


def bind_pdf(pages, file):
    reader = PdfReader(file)
    if ({p["page"] for p in pages} != set(range(1, len(pages) + 1)) or
            len(reader.pages) != len(pages)):
        raise ValueError("Require consecutive sheet numbers matching PDF page count")
    for sheet in pages:
        page = reader.pages[sheet["page"] - 1]
        size = sheet["size_mm"]
        paper = (float(page.mediabox.width) * 25.4 / 72, float(page.mediabox.height) * 25.4 / 72)
        if (not size or page.rotation or page.user_unit != 1 or page.cropbox != page.mediabox
                or any(abs(a - b) > 0.2 for a, b in zip(paper, size))):
            raise ValueError(f"Verify scale and page size on sheet {sheet['page']}")
    return hashlib.sha256(file.read_bytes()).hexdigest()


def screen(doc, path, tolerance):
    libs = {s[1]: s for s in children(one(doc, "lib_symbols"), "symbol")}
    wires = [LineString([point(x) for x in children(one(w, "pts"), "xy")]) for w in children(doc, "wire")]
    tree = STRtree(wires)
    bodies, hits, gaps = [], [], []
    counts = Counter(symbols=0, bodies=0, visible_pin_stems=0, wires=len(wires))

    def flag(kind, shape, **fields):
        hits.append(dict(kind=kind, boxes_mm=[[round(v, 6) for v in shape.bounds]], **fields))

    for symbol in children(doc, "symbol"):
        counts["symbols"] += 1
        ref, unit = instance(symbol, path)
        lib = libs.get(value(symbol, "lib_name", value(symbol, "lib_id")))
        if not lib or one(lib, "extends"):
            gaps.append(dict(kind="unresolved_symbol", ref=ref))
            continue
        body, pins = geometry(lib, symbol, unit)
        if body is None or not body.area:
            gaps.append(dict(kind="no_body_extent", ref=ref))
        else:
            counts["bodies"] += 1
            bodies.append((ref, body))
            core = body.buffer(-tolerance)
            for j in tree.query(core):
                cut = core & wires[j]
                if cut.length > tolerance:
                    flag("wire_through_body", cut, ref=ref)
        for number, stem in pins:
            counts["visible_pin_stems"] += 1
            for j in tree.query(stem):
                # 允许单点接触与正交引出，只报告同轴折入引脚内部的实长。
                cut = stem & wires[j]
                if cut.length > tolerance:
                    flag("pin_wire_overlap", cut, ref=ref, pin=number, length_mm=round(cut.length, 6))

    index = STRtree([b for _, b in bodies])
    for i, (ref, body) in enumerate(bodies):
        for j in index.query(body):
            if j <= i:
                continue
            other, rect = bodies[j]
            overlap = body & rect
            if overlap.area and not overlap.buffer(-tolerance / 2).is_empty:
                flag("body_overlap", overlap, refs=[ref, other])
    return dict(coverage=dict(counts), candidates=hits, incomplete=gaps)


def inspect(root, tolerance):
    base = root.resolve().parent
    pages, gaps, cache = [], [], {}

    def visit(file, name, parent, number, ancestors):
        if file in ancestors or not file.is_relative_to(base) or file.suffix.lower() != ".kicad_sch":
            gaps.append(dict(kind="invalid_sheet_path", sheet=name))
            return
        if file not in cache:
            cache[file] = load(file)
        doc = cache[file]
        path = parent or str(value(doc, "uuid", ""))
        if not parent:
            number = value(one(one(doc, "sheet_instances"), "path"), "page", "1")
        result = screen(doc, path, tolerance)
        result.update(sheet=name, page=int(number) if str(number).isdecimal() else None, size_mm=paper_size(doc))
        pages.append(result)
        for sheet in children(doc, "sheet"):
            props = {p[1].lower().replace(" ", ""): p[2] for p in children(sheet, "property")}
            numbers = {value(entry, "page") for project in children(one(sheet, "instances"), "project")
                       for entry in children(project, "path") if str(entry[1]).strip("/") == path}
            target = (file.parent / props["sheetfile"]).resolve()
            visit(target, name.rstrip("/") + "/" + props["sheetname"], path + "/" + str(value(sheet, "uuid")),
                  numbers.pop() if len(numbers) == 1 else None, ancestors | {file})

    visit(root.resolve(), "/", "", None, set())
    if not any(p["coverage"]["symbols"] for p in pages):
        gaps.append({"kind": "no_symbols"})
    return dict(pages=pages, incomplete=gaps, tolerance_mm=tolerance,
                candidate_count=sum(len(p["candidates"]) for p in pages))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--tolerance-mm", type=float, default=0.01)
    parser.add_argument("--pdf", type=Path, help="Bind findings to a verified full-size, ordered PDF export")
    args = parser.parse_args()
    if not math.isfinite(args.tolerance_mm) or not 0 <= args.tolerance_mm < 1:
        parser.error("Expected tolerance in [0, 1) mm")
    try:
        result = inspect(args.root, args.tolerance_mm)
        if args.pdf:
            result["source_sha256"] = bind_pdf(result["pages"], args.pdf)
    except (OSError, ValueError, IndexError, KeyError, TypeError, PdfReadError, sx.ExpectClosingBracket,
            sx.ExpectNothing, sx.ExpectSExp) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    if result["incomplete"] or any(p["incomplete"] for p in result["pages"]):
        return 2
    return int(bool(result["candidate_count"]))


if __name__ == "__main__":
    raise SystemExit(main())

"""Check first-level KiCad sheets, physical overview wires and a revision page."""

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path

import sexpdata as sx


def children(node, key):
    return [c for c in node if isinstance(c, list) and c and str(c[0]) == key]


def one(node, key):
    return next(iter(children(node, key)), [])


def point(node):
    return tuple(round(float(v), 6) for v in node[1:3])


def load(path):
    doc = sx.loads(path.read_text(encoding="utf-8-sig"))
    if not doc or str(doc[0]) != "kicad_sch":
        raise ValueError("Expected a KiCad schematic")
    return doc


def wires(doc, sheet, grid, findings, kind="wire"):
    """只在导线端点或显式节点分割。十字相交的投影不能自动短接。"""
    graph = defaultdict(set)
    junctions = {point(one(j, "at")) for j in children(doc, "junction")}
    axes = defaultdict(list)
    for wire in children(doc, kind):
        pts = [point(x) for x in children(one(wire, "pts"), "xy")]
        if len(pts) != 2:
            raise ValueError("Expected a two-point wire")
        a, b = sorted(pts)
        record = {"sheet": sheet, "segment_mm": [a, b], "layer": kind}
        if grid and any(abs(x - round(x / grid) * grid) > 1e-5 for x in a + b):
            findings.append(dict(record, kind="off_grid"))
        if a == b:
            findings.append(dict(record, kind="zero_length"))
            continue
        if a[0] != b[0] and a[1] != b[1]:
            findings.append(dict(record, kind="diagonal"))
            graph[a].add(b)
            graph[b].add(a)
            continue
        axis = 0 if a[0] == b[0] else 1
        axes[axis, a[axis]].append((a, b))
        inside = sorted(p for p in junctions if a < p < b and p[axis] == a[axis])
        for start, end in zip([a] + inside, inside + [b]):
            graph[start].add(end)
            graph[end].add(start)
    for intervals in axes.values():
        last = None
        for a, b in sorted(intervals):
            if last is not None and a < last:
                findings.append(dict(kind=f"{kind}_overlap", sheet=sheet, segment_mm=[a, min(last, b)]))
            last = max(last, b) if last else b
    for node, neighbors in graph.items():
        if len(neighbors) >= 4:
            findings.append(dict(kind="multiway", layer=kind, sheet=sheet, at_mm=node))
    return graph


def connected(graph, ports):
    """按实线分量归并首页端口，标量线与总线分别计算。"""
    groups, visited = [], set()
    for start in ports:
        if start in visited:
            continue
        pending, group = [start], []
        while pending:
            pt = pending.pop()
            if pt in visited:
                continue
            visited.add(pt)
            group.extend(ports.get(pt, []))
            pending.extend(graph.get(pt, set()) - visited)
        if len({sheet for sheet, pin in group}) > 1:
            groups.append(sorted(group))
    return groups


def on_segment(pt, graph):
    """入口允许落在直线中间，无需把每一段总线切开。"""
    if pt in graph:
        return True
    x, y = pt
    return any((a == x == c and b < y < d) or (b == y == d and a < x < c)
               for (a, b), neighbors in graph.items() for c, d in neighbors)


def wiring(doc, sheet, grid, findings):
    lines = wires(doc, sheet, grid, findings)
    buses = wires(doc, sheet, grid, findings, "bus")
    for entry in children(doc, "bus_entry"):
        x, y = point(one(entry, "at"))
        dx, dy = point(one(entry, "size"))
        a, b = (x, y), (round(x + dx, 6), round(y + dy, 6))
        record = dict(sheet=sheet, segment_mm=[a, b], layer="bus_entry")
        if grid and any(abs(v - round(v / grid) * grid) > 1e-5 for v in a + b):
            findings.append(dict(record, kind="off_grid"))
        if a == b or not any(on_segment(u, lines) and on_segment(v, buses)
                             for u, v in ((a, b), (b, a))):
            findings.append(dict(record, kind="bus_entry_mismatch"))
    return lines, buses


def page_numbers(sheet, root_id):
    return sorted({str(one(path, "page")[1]) for project in children(one(sheet, "instances"), "project")
                   for path in children(project, "path")
                   if str(path[1]).strip("/") == root_id and one(path, "page")})


def notes(doc):
    # 标记仅用于定位人工复核项，出现次数不代表注释正确或充分。
    text = "\n".join(str(item[1]).upper() for kind in ("text", "text_box") for item in children(doc, kind))
    return {tag: text.count(tag) for tag in ("[CALC]", "[LOGIC]", "[LAYOUT]", "[VARIANT / DNP]")}


def inspect(root, revision, grid):
    base = root.parent.resolve()
    doc = load(root)
    root_id = str(one(doc, "uuid")[1])
    root_pages = [str(one(path, "page")[1]) for path in children(one(doc, "sheet_instances"), "path")
                  if path[1] == "/" and one(path, "page")]
    findings, gaps, sheets = [], [], []
    graph, buses = wiring(doc, "/", grid, findings)
    ports = defaultdict(list)
    saved = {}
    for sheet in children(doc, "sheet"):
        fields = {str(p[1]).lower().replace(" ", ""): str(p[2]) for p in children(sheet, "property")}
        name = fields["sheetname"]
        source = (base / fields["sheetfile"]).resolve()
        if not source.is_relative_to(base) or source.suffix.lower() != ".kicad_sch":
            gaps.append({"sheet": name, "kind": "outside_root"})
            continue
        if source not in saved:
            saved[source] = load(source)
        child = saved[source]
        wiring(child, name, grid, findings)
        if children(child, "sheet"):
            gaps.append({"sheet": name, "kind": "nested_hierarchy"})
        pins = children(sheet, "pin")
        declared, actual = defaultdict(set), defaultdict(set)
        for pin in pins:
            key = str(pin[1])
            declared[key].add(str(pin[2]))
            ports[point(one(pin, "at"))].append([name, key])
        for label in children(child, "hierarchical_label"):
            actual[str(label[1])].add(str(one(label, "shape")[1]))
        for key in sorted(declared.keys() | actual.keys()):
            if declared[key] != actual[key]:
                findings.append(dict(kind="port_mismatch", sheet=name, port=key,
                                     parent=sorted(declared[key]), child=sorted(actual[key])))
        pages = page_numbers(sheet, root_id)
        sheets.append(dict(sheet=name, pages=pages, ports=len(pins), labels=len(actual), notes=notes(child)))
        if revision and name == revision:
            electrical = ("symbol", "wire", "bus", "label", "global_label", "junction",
                          "bus_entry", "no_connect", "sheet")
            if pins or actual or any(children(child, t) for t in electrical):
                findings.append(dict(kind="electrical_revision_page", sheet=name))

    groups = connected(graph, ports)
    bus_groups = connected(buses, ports)
    linked = {sheet for group in groups + bus_groups for sheet, pin in group}
    for entry in sheets:
        name = entry["sheet"]
        if name != revision and name not in linked:
            findings.append(dict(kind="no_direct_sheet_link", sheet=name))
    if revision:
        matches = [s for s in sheets if s["sheet"] == revision]
        if len(matches) != 1:
            findings.append(dict(kind="revision_sheet_count", count=len(matches)))
        elif any(len(p) != 1 or not p[0].isdecimal() for p in [root_pages] + [s["pages"] for s in sheets]):
            gaps.append(dict(kind="ambiguous_page_order"))
        else:
            pages = [int(root_pages[0])] + [int(s["pages"][0]) for s in sheets]
            if len(set(pages)) != len(pages):
                gaps.append(dict(kind="duplicate_page_numbers"))
            elif int(matches[0]["pages"][0]) != max(pages):
                findings.append(dict(kind="revision_not_last"))
    return dict(root_notes=notes(doc), sheets=sheets, direct_groups=groups, bus_groups=bus_groups,
                findings=findings, incomplete=gaps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--revision-sheet", help="Exact overview sheet name of the revision page")
    parser.add_argument("--grid-mm", type=float)
    args = parser.parse_args()
    if args.grid_mm is not None and (not math.isfinite(args.grid_mm) or args.grid_mm <= 0):
        parser.error("Expected a positive grid")
    try:
        result = inspect(args.root, args.revision_sheet, args.grid_mm)
    except (OSError, ValueError, KeyError, IndexError, TypeError,
            sx.ExpectClosingBracket, sx.ExpectNothing, sx.ExpectSExp) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 2 if result["incomplete"] else int(bool(result["findings"]))


if __name__ == "__main__":
    raise SystemExit(main())

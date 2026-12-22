"""Find straight track centreline candidates in a saved board using KiCad Python."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from math import gcd


@dataclass(frozen=True)
class Segment:
    start: tuple
    end: tuple
    net: str
    uid: str


def side(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def relation(first, second):
    a, b = sorted((first.start, first.end))
    c, d = sorted((second.start, second.end))
    # 用整数判断方向。共线时按端点字典序求区间，垂直线也适用。
    u, v = side(a, b, c), side(a, b, d)
    if u == v == 0:
        if (a, b) == (c, d):
            return "duplicate"
        if max(a, c) < min(b, d):
            return "overlap"
    if u * v < 0 and side(c, d, a) * side(c, d, b) < 0:
        return "crossing"
    return None


def detail(segment):
    return {"uuid": segment.uid, "net": segment.net,
            "start_nm": segment.start, "end_nm": segment.end}


def add_rays(junctions, point, segment):
    for x, y in (segment.start, segment.end):
        dx, dy = x - point[0], y - point[1]
        g = gcd(dx, dy)
        if g:
            junctions[point][(dx // g, dy // g)] = segment


def inspect_layer(segments):
    active = []
    junctions = defaultdict(dict)
    # 按左端扫过，仅比较横向范围相交的线段。
    for s in sorted(segments, key=lambda t: min(t.start, t.end)):
        if s.start == s.end:
            yield {"kind": "zero_length", "tracks": [detail(s)]}
            continue
        left = min(s.start[0], s.end[0])
        active = [t for t in active if max(t.start[0], t.end[0]) >= left]
        for t in active:
            kind = relation(s, t)
            if kind:
                yield {"kind": kind, "tracks": [detail(t), detail(s)]}
                continue
            # 未打断的主线两侧各有一个 T 接时，也要统计主线的两个方向。
            for trunk, branch in ((s, t), (t, s)):
                a, b = sorted((trunk.start, trunk.end))
                for p in (branch.start, branch.end):
                    if a < p < b and side(a, b, p) == 0:
                        add_rays(junctions, p, trunk)
        active.append(s)
        add_rays(junctions, s.start, s)
        add_rays(junctions, s.end, s)
    for point, rays in junctions.items():
        if len(rays) >= 4:
            yield {"kind": "multiway", "at_nm": point,
                   "tracks": [detail(s) for s in dict.fromkeys(rays.values())]}


def inspect_board(board, pcbnew):
    layers = defaultdict(list)
    skipped = Counter()
    for t in board.GetTracks():
        if isinstance(t, pcbnew.PCB_VIA):
            skipped["vias"] += 1
        elif type(t) is pcbnew.PCB_TRACK:
            a, b = t.GetStart(), t.GetEnd()
            layers[board.GetLayerName(t.GetLayer())].append(
                Segment((a.x, a.y), (b.x, b.y), t.GetNetname(), t.m_Uuid.AsString())
            )
        else:
            skipped[type(t).__name__] += 1
    return {
        "kicad": pcbnew.GetBuildVersion(),
        "straight_segments": {name: len(items) for name, items in layers.items()},
        "skipped": skipped,
        "candidates": [
            {"layer": name, **candidate}
            for name, items in layers.items() for candidate in inspect_layer(items)
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board")
    args = parser.parse_args()
    try:
        import pcbnew
        board = pcbnew.LoadBoard(args.board)
        if not board:
            parser.error("Cannot read board")
        result = inspect_board(board, pcbnew)
    except (ImportError, AttributeError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    if not result["straight_segments"] or result["skipped"].keys() - {"vias"}:
        return 2
    return int(bool(result["candidates"]))


if __name__ == "__main__":
    raise SystemExit(main())

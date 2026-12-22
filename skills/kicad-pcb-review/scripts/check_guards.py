"""按名称复量已填充包地铜、缝合孔环和相邻整面地。坐标及间隙单位 mm。"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess

import shapely as sh
from check_clearance import shape


def inspect(data, layer, reference, net, names, limit):
    objects = [dict(t, solid=shape(t)) for t in data["items"]
               if t["layer"] in (layer, reference) and t["kind"] not in ("court", "npth")]
    plane = sh.union_all([t["solid"] for t in objects if t["layer"] == reference
                          and t["kind"] == "zone" and t["net"] == net and t["filled"]])
    surface = [t for t in objects if t["layer"] == layer]
    others = [t for t in surface if t["net"] != net]
    if plane.is_empty or not others or layer == reference:
        raise ValueError("Check reference, net and layer selection")
    result = []
    for name in names:
        zone, = [t for t in surface if t["kind"] == "zone" and t.get("name") == name and t["net"] == net]
        body = zone["solid"]
        if body.is_empty or not zone["filled"]:
            raise ValueError(f"Empty zone {name}")
        vias = [t for t in surface if t["kind"] == "via" and t["net"] == net and t["solid"].intersects(body)]
        # 只有参考层也有孔环且孔心落入实铺地的孔，才计为本次直接锚点。
        anchors = [t for t in vias if plane.covers(sh.Point(t["at"])) and
                   any(q["layer"] == reference and q["uid"] == t["uid"] for q in objects)]
        free = sum(not any(p.intersects(v["solid"]) for v in anchors) for p in sh.get_parts(body))
        distances = []
        for src in [zone, *vias]:
            other = min(others, key=lambda t: src["solid"].distance(t["solid"]))
            line = sh.shortest_line(src["solid"], other["solid"])
            distances.append(dict(uid=src["uid"], kind=src["kind"], gap_mm=line.length, to=other["uid"],
                                  other_net=other["net"], xy=list(line.coords)))
        result.append(dict(name=name, area_mm2=body.area, uncovered_mm2=(body-plane).area,
                           vias=len(vias), anchors=len(anchors), unanchored_parts=free, distances=distances,
                           review=bool(free or any(r["gap_mm"] < limit-1e-9 for r in distances))))
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("board", type=Path)
    p.add_argument("--kicad-python", required=True)
    p.add_argument("--layer", required=True)
    p.add_argument("--reference", required=True)
    p.add_argument("--net", required=True)
    p.add_argument("--zone", action="append", required=True)
    p.add_argument("--min-mm", type=float, required=True)
    a = p.parse_args()
    if not math.isfinite(a.min_mm) or a.min_mm <= 0:
        p.error("Invalid clearance")
    try:
        digest = sha256(a.board.read_bytes()).hexdigest()
        reader = Path(__file__).with_name("board_reader.py")
        data = json.loads(subprocess.check_output([a.kicad_python, "-B", reader, a.board, "--clearance"]))
        zones = inspect(data, a.layer, a.reference, a.net, a.zone, a.min_mm)
        if sha256(a.board.read_bytes()).hexdigest() != digest:
            raise ValueError("Board changed")
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        p.error(str(error))
    print(json.dumps(dict(sha256=digest, layer=a.layer, reference=a.reference, net=a.net,
                          min_mm=a.min_mm, zones=zones, incomplete=data["incomplete"]), indent=2))
    raise SystemExit(2 if data["incomplete"] else int(any(t["review"] for t in zones)))

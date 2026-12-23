"""列出当前保存板上小于设计目标的铜间距、同网缝及开窗，以 UUID 复核局部例外。"""
import argparse
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess

import shapely as sh

from check_clearance import analyze, shape
from geometry import pairs


def audit(data, target=.15):
    # 不读取 DRC 排除表。即使自定义规则允许，也必须出现在小间隙清单。
    report = analyze(data, target, target)
    hits = report["findings"]
    for layer in data["layers"]:
        objects = [dict(t, shape=shape(t)) for t in data["items"]
                   if t["layer"] == layer and t["kind"] not in ("court", "npth")]
        objects = [o for o in objects if not o["shape"].is_empty]
        for a, b in pairs(objects, margin=target):
            pad_via = {a["kind"], b["kind"]} == {"pad", "via"}
            same = a["net"] and a["net"] == b["net"]
            if same and not pad_via:
                continue
            link = sh.shortest_line(a["shape"], b["shape"])
            if link.length >= target - 1e-9:
                continue
            hits.append(dict(kind="same_pad_via" if same else "copper", layer=layer,
                             gap_mm=round(link.length, 9), at_mm=list(link.centroid.coords[0]),
                             objects=[{k:o[k] for k in ("uid","kind","ref","pin","net") if k in o}
                                      for o in (a,b)]))
    report.update(target_mm=target, counts=Counter(t["kind"] for t in hits))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("--kicad-python", required=True)
    parser.add_argument("--target-mm", type=float, default=.15)
    a = parser.parse_args()
    if not math.isfinite(a.target_mm) or a.target_mm <= .00005:
        parser.error("Target must exceed geometry tolerance")
    try:
        digest = sha256(a.board.read_bytes()).hexdigest()
        reader = Path(__file__).with_name("board_reader.py")
        data = json.loads(subprocess.check_output([a.kicad_python,"-B",reader,a.board.resolve(),"--clearance"]))
        result = audit(data, a.target_mm)
        if digest != sha256(a.board.read_bytes()).hexdigest():
            raise ValueError("Board changed during inspection")
    except (OSError, ValueError, subprocess.CalledProcessError, sh.errors.GEOSException) as exc:
        parser.error(str(exc))
    result.update(sha256=digest, kicad=data["version"])
    print(json.dumps(result, indent=2))
    return 2 if result["incomplete"] else int(bool(result["findings"]))


if __name__ == "__main__":
    raise SystemExit(main())

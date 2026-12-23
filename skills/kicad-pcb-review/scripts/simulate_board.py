"""从当前和基线 KiCad 板图提取四层铜与供电端口，运行热和寄生筛查。"""
import argparse
import csv
import hashlib
import json
import subprocess
from pathlib import Path
import numpy as np
import shapely as sh
from check_routing import load_layers
from board_physics import strip, sheet, thermal

def geometry(p, python):
    import board_physics
    reader = Path(board_physics.__file__).with_name('board_reader.py')
    return load_layers(json.loads(subprocess.check_output([python, "-B", reader, str(p)])))

def copper_model(layers, cfg, pitch, meta):
    net, sources, ports = cfg["net"], cfg["source"], cfg["ports"]
    layer = cfg["layer"]
    parts = [t for t in layers[layer] if t["net"] == net]
    vias = {tuple(v["at"]): v["hole"]/2 for v in parts if v["kind"] == "via"}
    body, = [p for p in sh.get_parts(sh.union_all([v["shape"] for v in parts])) if p.contains(sh.Point(sources[0]))]
    terminals = [[(*pt, vias[tuple(pt)]) for pt in group] for group in [sources, *ports]]
    return sheet(body.simplify(.002), terminals, meta["copper"][layer], meta["temperature"], pitch)

def run(layers, meta, out, stage):
    if meta.get("plane"):
        plane = dict(meta["plane"])
        # 改板时端口孔可移动。按同一组电气端点逐版指定实际孔坐标。
        plane.update(plane.get("coordinates", {}).get(stage, {}))
        for h in plane["mesh"]:
            z = copper_model(layers, plane, h, meta)
            np.savetxt(out/f"{stage}-{h}.csv", z, delimiter=",", fmt="%.9f")
            print(meta["plane"]["net"], stage, h, z.diagonal(), flush=True)
    # 逐段列出，短线不外推长直自感公式。阻值含平行和支线时不可直接相加。
    with (out/f"{stage}-RL.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow("layer net uuid length_mm width_mm mOhm partial_nH".split())
        for layer, objs in layers.items():
            for t in objs:
                if "path" not in t:
                    continue
                length = t["path"].length
                r, l = strip(length, t["width"], meta["copper"][layer], meta["temperature"])
                w.writerow([layer, t["net"], t["uid"], round(length, 6), t["width"], round(r, 6),
                            "" if l is None else round(l, 6)])
    board = sh.box(*meta["box"])
    if meta.get("radius"):
        r = meta["radius"]
        board = board.buffer(-r).buffer(r)
    for x, y, r in meta.get("holes", []):
        board -= sh.Point(x, y).buffer(r)
    results = []
    for pitch in meta["mesh"]:
        for ambient, h, scale in meta["cases"]:
            powers = {k: v*scale for k, v in meta["W"].items()}
            field, summary = thermal(board, layers, meta["copper"], meta["fr4"], powers, ambient, h, pitch)
            i, j = np.unravel_index(np.nanargmax(field), field.shape)
            results.append(dict(mesh=pitch, ambient=ambient, h=h, watts=powers, **summary,
                                xy=[meta["box"][0]+(j+.5)*pitch, meta["box"][1]+(i+.5)*pitch]))
            if pitch == min(meta["mesh"]) and [ambient, h, scale] == meta["cases"][0]:
                np.save(out/f"{stage}-T.npy", field)
    return results

if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline", type=Path)
    cli.add_argument("current", type=Path)
    cli.add_argument("model", type=Path)
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--kicad-python", required=True)
    args = cli.parse_args()
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    meta = json.loads(args.model.read_bytes())
    results = {}
    for stage, board in [("baseline", args.baseline), ("current", args.current)]:
        digest = hashlib.sha256(board.read_bytes()).hexdigest()
        if meta[stage] != digest:
            raise ValueError(f"Unexpected input {stage}")
        layers = geometry(board, args.kicad_python)
        if hashlib.sha256(board.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Input changed while reading {stage}")
        results[stage] = run(layers, meta, out, stage)
    (out/"Thermal.json").write_bytes(json.dumps(results, indent=2).encode())

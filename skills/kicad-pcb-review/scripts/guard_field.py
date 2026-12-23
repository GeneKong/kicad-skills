"""局部准静电筛查。用两层等势边界的谱域格林函数求 Maxwell 电容矩阵 (fF)。"""
import numpy as np
import shapely as sh
from scipy.fft import rfft2, irfft2, next_fast_len, rfftfreq, fftfreq
from scipy.sparse.linalg import LinearOperator, cg


def green(nx, ny, step, h, er, thickness, top_er):
    # z=-h 接地，z=0 与 z=t 为铜的两面。对每个平面波求解介质和上部空间的电势。
    k = 2*np.pi*np.hypot(fftfreq(ny, step)[:,None], rfftfreq(nx, step))
    k[0,0] = 1.e-10
    through = top_er*k / np.sinh(k*thickness)
    mid = top_er*k / np.tanh(k*thickness)
    a = er*k/np.tanh(k*h) + mid
    b = mid + top_er*k
    scale = 1 / ((a*b-through**2)*8.8541878128*step**2)
    return b*scale, through*scale, a*scale


def capacitance(objects, box, nodes, step, h, er, thickness, top_er=1):
    """传入实际轮廓。窗口内同网等势，未激励导体固定为零电位。窗口按周期延拓。"""
    x0,y0,x1,y1 = box
    nx = next_fast_len(round((x1-x0)/step), real=True)
    ny = next_fast_len(round((y1-y0)/step), real=True)
    x = x0+(np.arange(nx)+.5)*step
    y = y0+(np.arange(ny)+.5)*step
    labels = np.zeros((ny,nx), dtype=np.int32)
    for net, poly in objects.items():
        pick = sh.contains_xy(poly, x, y[:,None])
        if np.any(labels[pick]):
            raise ValueError("Overlapping conductors")
        labels[pick] = 1+nodes.index(net) if net in nodes else -1
    ii = np.flatnonzero(labels)
    ports = labels.ravel()[ii]
    if not all(i+1 in ports for i in range(len(nodes))):
        raise ValueError("Missing ports")
    g00,g01,g11 = green(nx,ny,step,h,er,thickness,top_er)
    grid = np.zeros((2,ny,nx))
    def apply(q):
        grid.reshape(2,-1)[:,ii] = q.reshape(2,-1)
        a,b = rfft2(grid)
        v = irfft2(np.array([g00*a+g01*b,g01*a+g11*b]),s=(ny,nx))
        return v.reshape(2,-1)[:,ii].ravel()
    size = len(ii)*2
    op = LinearOperator((size,size), matvec=apply, dtype=float)
    m = np.zeros((len(nodes),len(nodes)))
    for col in range(len(nodes)):
        q,info = cg(op, np.tile(ports==col+1,2).astype(float), rtol=1e-8, maxiter=500)
        if info:
            raise ValueError(f"CG did not converge {info}")
        total = q.reshape(2,-1).sum(axis=0)
        for row in range(len(nodes)):
            m[row,col] = total[ports==row+1].sum()
    if not np.allclose(m,m.T,atol=2e-5) or np.min(np.linalg.eigvalsh(m)) <= 0:
        raise ValueError("Check reciprocity or port definition")
    return (m+m.T)/2


def section(layers, name, nodes, step, h, er, thickness, top_er=1, margin=1.4):
    """地铜作用与同版虚拟删除对照，其他走线、焊盘、泪滴及孔环保留。"""
    z, = [o for o in layers if o.get("name")==name and o["kind"]=="zone"]
    if not z["filled"] or z["shape"].is_empty:
        raise ValueError(name)
    x,y,u,v = z["shape"].bounds
    box = (x-margin,y-margin,u+margin,v+margin)
    window = sh.box(*box)
    groups = {}
    for o in layers:
        if o is z or not o["shape"].intersects(window):
            continue
        groups.setdefault(o["net"],[]).append(o["shape"] & window)
    copper = {net:sh.union_all(parts) for net,parts in groups.items()}
    def solve():
        return capacitance(copper, box, nodes, step, h, er, thickness, top_er)
    base = solve()
    copper[z["net"]] = copper.get(z["net"],sh.Polygon()).union(z["shape"])
    actual = solve()
    return base,actual


def overlaps(layers, adjacency, limit=10.):
    """按铜区逐项虚拟删除，仅计算邻层异网正对的平行板项。尺寸单位为 mm。"""
    tree = {k: sh.STRtree([o["shape"] for o in group]) for k, group in layers.items()}
    for layer, group in layers.items():
        for zone in group:
            area = zone["shape"]
            if zone["kind"] != "zone" or not 0 < area.area <= limit:
                continue
            same = [group[i]["shape"] for i in tree[layer].query(area)
                    if group[i] is not zone and group[i]["net"] == zone["net"]]
            patch = area - sh.union_all(same)
            contributions = {}
            for other, h, er in adjacency[layer]:
                by_net = {}
                for i in tree[other].query(patch):
                    obj = layers[other][i]
                    if obj["net"] != zone["net"]:
                        by_net.setdefault(obj["net"], []).append(obj["shape"])
                for net, shapes in by_net.items():
                    shared = patch.intersection(sh.union_all(shapes)).area
                    if shared:
                        contributions[other, net] = 8.8541878128 * er * shared / h
            yield zone, patch.area, contributions


if __name__ == "__main__":
    import argparse
    import hashlib
    import json
    from pathlib import Path
    import subprocess
    from check_routing import load_layers

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("--kicad-python", required=True)
    parser.add_argument("--layer", default="F.Cu")
    parser.add_argument("--zone", required=True)
    parser.add_argument("--port", action="append", required=True)
    for key, default in [("h", None), ("er", None), ("thickness", None),
                         ("top-er", 1.), ("step", .025), ("margin", 1.4)]:
        parser.add_argument("--"+key, type=float, default=default, required=default is None)
    args = parser.parse_args()
    dims = (args.step, args.h, args.er, args.thickness, args.top_er, args.margin)
    if not all(np.isfinite(x) and x > 0 for x in dims) or len(set(args.port)) != len(args.port):
        parser.error("Expect positive dimensions and distinct ports")
    digest = hashlib.sha256(args.board.read_bytes()).hexdigest()
    data = json.loads(subprocess.check_output([args.kicad_python, "-B",
                      Path(__file__).with_name("board_reader.py"), args.board.resolve()]))
    if data.get("incomplete") or digest != hashlib.sha256(args.board.read_bytes()).hexdigest():
        parser.error("Incomplete input or board changed")
    rows = load_layers(data)[args.layer]
    zone, = [r for r in rows if r.get("name") == args.zone and r["kind"] == "zone"]
    if zone["net"] in args.port:
        parser.error("Guard must be separate from the active ports")
    base, actual = section(rows, args.zone, args.port, *dims)
    print(json.dumps(dict(sha256=digest, settings=vars(args), without_fF=base.tolist(),
                          with_fF=actual.tolist(), delta_fF=(actual-base).tolist()),
                     default=str, indent=2))

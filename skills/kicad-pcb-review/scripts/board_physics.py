"""只读板级近似模型，输入 board_reader.read 的已填充几何，单位 mm。"""
import math

import numpy as np
import shapely as sh
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree


def laplacian(n, a, b, g):
    return coo_matrix((np.r_[g, g, -g, -g], (np.r_[a, b, a, b], np.r_[a, b, b, a])),
                      shape=(n, n)).tocsr()


def strip(length, width, um, temperature):
    """直导体直流电阻 (mΩ) 与长直矩形截面部分自感 (nH)，不计回流和互感。"""
    if min(length, width, um) <= 0:
        raise ValueError("Invalid conductor")
    r = 17.24 * (1 + .00393 * (temperature - 20)) * length / (width * um)
    ratio = length / (width + um / 1000)
    l = .2 * length * (math.log(2 * ratio) + .5 + .2235 / ratio) if ratio >= 3 else None
    return r, l


def sheet(poly, contacts, um, temperature, pitch):
    """单块连续铜面，contacts 为端口列表。每端口可并接多个 (x,y,r) 圆接触，首端口为源。"""
    import triangle
    if not poly.is_valid or poly.geom_type != "Polygon" or min(um, pitch) <= 0 or len(contacts) < 2:
        raise ValueError("Invalid sheet or ports")
    points, edges, holes = [], [], []
    for j, ring in enumerate([poly.exterior, *poly.interiors]):
        ids = np.arange(len(points), len(points) + len(ring.coords) - 1)
        edges.extend(zip(ids, np.roll(ids, -1)))
        points.extend(list(ring.coords)[:-1])
        if j:
            holes.append(sh.Polygon(ring).representative_point().coords[0])
    for port in contacts:
        if not port:
            raise ValueError("Empty port")
        for x, y, r in port:
            if r <= 0 or not poly.contains(sh.Point(x, y)) or poly.boundary.distance(sh.Point(x, y)) <= r:
                raise ValueError(f"Invalid contact {(x, y, r)}")
            points.extend(sh.Point(x, y).buffer(r, quad_segs=4).exterior.coords[:-1])
    mesh = dict(vertices=points, segments=edges)
    if holes:
        mesh["holes"] = holes
    mesh = triangle.triangulate(mesh, f"pq20a{pitch*pitch/2:.9f}Q")
    v, t = mesh["vertices"], mesh["triangles"]
    tree = cKDTree(v)
    ids = np.arange(len(v)) + len(contacts)
    for n, port in enumerate(contacts):
        for x, y, r in port:
            pick = tree.query_ball_point((x, y), r + 1e-7)
            if not pick or np.any(ids[pick] < len(contacts)):
                raise ValueError("Overlapping or unresolved contacts")
            ids[pick] = n
    _, ids = np.unique(ids, return_inverse=True)
    # 线性三角元，消去等电位的圆接触，端口 0 作电位基准。
    a, b, c = np.vstack([np.roll(t, i, axis=1) for i in range(3)]).T
    u, w = v[a] - v[c], v[b] - v[c]
    cot = (u*w).sum(axis=1) / np.abs(u[:, 0]*w[:, 1] - u[:, 1]*w[:, 0])
    m = laplacian(ids.max()+1, ids[a], ids[b], .5*cot / strip(1, 1, um, temperature)[0])
    rhs = np.eye(m.shape[0]-1, len(contacts)-1)
    sol = spsolve(m[1:, 1:], rhs).reshape(rhs.shape)
    if not np.allclose(m[1:, 1:] @ sol, rhs, atol=1e-7):
        raise ValueError("Sheet current imbalance")
    return sol[:len(contacts)-1]


def thermal(board, layers, copper_um, fr4_mm, watts, ambient, h, pitch, k_cu=390, k_fr4=.3):
    """薄板稳态有限体积近似，两面散热。返回板温场及输入、流出功率。"""
    if min(h, pitch, fr4_mm, k_cu, k_fr4, *copper_um.values()) <= 0 or set(layers) != set(copper_um):
        raise ValueError("Check board, stackup and boundary")
    x0, y0, x1, y1 = board.bounds
    x, y = np.meshgrid(np.arange(x0+pitch/2, x1, pitch), np.arange(y0+pitch/2, y1, pitch))
    inside = sh.contains_xy(board, x, y)
    ids = np.full(x.shape, -1)
    ids[inside] = np.arange(inside.sum())
    conduct = np.full(x.shape, fr4_mm * .001 * k_fr4)
    def weight(shape):
        sh.prepare(shape)
        return sum(sh.contains_xy(shape, x+dx*pitch, y+dy*pitch).astype(float)
                   for dx in (-.25, .25) for dy in (-.25, .25)) / 4
    for name, objects in layers.items():
        if any(o["kind"] == "zone" and not o["filled"] for o in objects):
            raise ValueError("Unfilled copper")
        cu = sh.union_all([o["shape"] for o in objects])
        conduct += weight(cu) * copper_um[name] * 1e-6 * k_cu
    power = np.zeros(inside.sum())
    for ref, value in watts.items():
        contact = sh.union_all([o["shape"] for group in layers.values() for o in group
                                if o["kind"] == "pad" and o["ref"] == ref and o["mounted"]])
        w = weight(contact)[inside]
        if value < 0 or not w.sum():
            raise ValueError(f"Invalid or unresolved heat source {ref}")
        power += w * value / w.sum()
    # 共边用两格热导的调和平均，外边绝热，孔洞无热源和对流。
    sink = 2*h*(pitch*.001)**2
    matrix = diags(np.full(len(power), sink))
    for idx, g in [(ids, conduct), (ids.T, conduct.T)]:
        valid = (idx[1:] >= 0) & (idx[:-1] >= 0)
        edges = 2 / (1/g[1:] + 1/g[:-1])
        matrix += laplacian(len(power), idx[1:][valid], idx[:-1][valid], edges[valid])
    rise = spsolve(matrix.tocsr(), power)
    loss = rise.sum() * sink
    if not math.isclose(loss, power.sum(), abs_tol=1e-7):
        raise ValueError("Heat imbalance")
    field = np.full(x.shape, np.nan)
    field[inside] = ambient + rise
    return field, dict(peak_C=float(np.max(rise)+ambient), mean_C=float(rise.mean()+ambient),
                       heat_W=float(power.sum()), loss_W=float(loss))

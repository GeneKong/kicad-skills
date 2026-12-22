"""Read saved KiCad 10 geometry from the Python supplied with KiCad."""

import json
import sys

import pcbnew as k


def mm(point):
    return [k.ToMM(point.x), k.ToMM(point.y)]


def polygons(outlines):
    def vertices(loop):
        return [mm(loop.CPoint(i)) for i in range(loop.PointCount())]

    return [
        [vertices(outlines.Outline(i)),
         [vertices(outlines.Hole(i, j)) for j in range(outlines.HoleCount(i))]]
        for i in range(outlines.OutlineCount())
    ]


def identity(obj):
    return obj.m_Uuid.AsString()


def read(path, clearance=False):
    board = k.LoadBoard(path)
    if not board:
        raise ValueError("Cannot load board")
    layers = list(board.GetEnabledLayers().CuStack())
    sides = [i for i in layers if i in (k.F_Cu, k.B_Cu)]
    mask = {k.F_Cu: k.F_Mask, k.B_Cu: k.B_Mask}
    incomplete = []
    items = []
    for fp in board.GetFootprints():
        owner = identity(fp)
        for layer in sides:
            rings = polygons(fp.GetCourtyard(layer))
            if rings or layer == fp.GetLayer():
                items.append(dict(kind="court", layer=k.LayerName(layer), owner=owner,
                                  uid=owner, ref=fp.GetReference(), rings=rings,
                                  at=mm(fp.GetPosition()), mounted=layer == fp.GetLayer()))
        for pad in fp.Pads():
            if pad.GetAttribute() == k.PAD_ATTRIB_NPTH:
                if clearance:
                    # 机械孔仅作为开窗，不将孔的轮廓当成铜。
                    if pad.GetShape() != k.PAD_SHAPE_CIRCLE or pad.GetSize() != pad.GetDrillSize():
                        incomplete.append(["nonstandard NPTH", identity(pad)])
                        continue
                    for layer in sides:
                        if pad.IsOnLayer(mask[layer]):
                            items.append(dict(kind="npth", owner=owner, uid=identity(pad), net="",
                                              ref=fp.GetReference(), layer=k.LayerName(layer),
                                              at=mm(pad.GetPosition()), width=k.ToMM(pad.GetSize().x),
                                              mask_margin=k.ToMM(pad.GetSolderMaskExpansion(mask[layer]))))
                continue
            for layer in layers:
                if clearance and layer in mask and pad.IsOnLayer(mask[layer]) and not pad.IsOnLayer(layer):
                    incomplete.append(["mask-only pad", identity(pad)])
                if pad.IsOnLayer(layer) and pad.FlashLayer(layer):
                    items.append(dict(kind="pad", layer=k.LayerName(layer), uid=identity(pad),
                                      owner=owner, ref=fp.GetReference(), pin=pad.GetNumber(),
                                      mounted=layer == fp.GetLayer(),
                                      at=mm(pad.GetPosition()), net=pad.GetNetname(),
                                      rings=polygons(pad.GetEffectivePolygon(layer)),
                                      barrel=pad.GetAttribute() == k.PAD_ATTRIB_PTH))
                    if clearance:
                        # 额外间隙检查使用细分铜边，并按实际面读取局部阻焊扩展。
                        poly = k.SHAPE_POLY_SET()
                        pad.TransformShapeToPolygon(poly, layer, 0, 25, k.ERROR_INSIDE)
                        items[-1]["rings"] = polygons(poly)
                        if layer in mask and pad.IsOnLayer(mask[layer]):
                            items[-1]["mask_margin"] = k.ToMM(pad.GetSolderMaskExpansion(mask[layer]))
    for route in board.GetTracks():
        common = dict(net=route.GetNetname(), uid=identity(route))
        if route.Type() == k.PCB_VIA_T:
            for layer in layers:
                if route.IsOnLayer(layer) and route.FlashLayer(layer):
                    items.append(dict(common, kind="via", layer=k.LayerName(layer), barrel=True,
                                      at=mm(route.GetPosition()), width=k.ToMM(route.GetWidth(layer)),
                                      hole=k.ToMM(route.GetDrillValue())))
                    if clearance and layer in mask and not route.IsTented(mask[layer]):
                        incomplete.append(["exposed via", identity(route), k.LayerName(layer)])
        elif route.Type() in (k.PCB_TRACE_T, k.PCB_ARC_T):
            data = dict(common, kind="line", layer=k.LayerName(route.GetLayer()),
                        start=mm(route.GetStart()), end=mm(route.GetEnd()), width=k.ToMM(route.GetWidth()))
            if route.Type() == k.PCB_ARC_T:
                data.update(kind="arc", center=mm(route.GetCenter()), mid=mm(route.GetMid()))
            items.append(data)
        else:
            raise ValueError("Unsupported route geometry")
    for zone in board.Zones():
        if zone.GetIsRuleArea():
            continue
        outline = polygons(zone.Outline())
        for layer in layers:
            if zone.IsOnLayer(layer):
                items.append(dict(kind="zone", uid=identity(zone), layer=k.LayerName(layer),
                                  net=zone.GetNetname(), name=zone.GetZoneName(), at=mm(zone.GetPosition()), outline=outline,
                                  filled=zone.IsFilled(), rings=polygons(zone.GetFilledPolysList(layer))))
    if clearance:
        for drawing in [*board.GetDrawings(), *(g for f in board.GetFootprints() for g in f.GraphicalItems())]:
            if drawing.GetLayer() in layers or drawing.GetLayer() in mask.values():
                incomplete.append(["copper or mask graphic", identity(drawing)])
    return dict(version=k.GetBuildVersion(), layers=[k.LayerName(i) for i in layers], items=items,
                incomplete=incomplete)


if __name__ == "__main__":
    print(json.dumps(read(sys.argv[1], "--clearance" in sys.argv[2:])))

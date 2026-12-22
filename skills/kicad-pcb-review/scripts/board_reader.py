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


def read(path):
    board = k.LoadBoard(path)
    if not board:
        raise ValueError("Cannot load board")
    layers = list(board.GetEnabledLayers().CuStack())
    sides = [i for i in layers if i in (k.F_Cu, k.B_Cu)]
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
                continue
            for layer in layers:
                if pad.IsOnLayer(layer) and pad.FlashLayer(layer):
                    items.append(dict(kind="pad", layer=k.LayerName(layer), uid=identity(pad),
                                      owner=owner, ref=fp.GetReference(), pin=pad.GetNumber(),
                                      mounted=layer == fp.GetLayer(),
                                      at=mm(pad.GetPosition()), net=pad.GetNetname(),
                                      rings=polygons(pad.GetEffectivePolygon(layer)),
                                      barrel=pad.GetAttribute() == k.PAD_ATTRIB_PTH))
    for route in board.GetTracks():
        common = dict(net=route.GetNetname(), uid=identity(route))
        if route.Type() == k.PCB_VIA_T:
            for layer in layers:
                if route.IsOnLayer(layer) and route.FlashLayer(layer):
                    items.append(dict(common, kind="via", layer=k.LayerName(layer), barrel=True,
                                      at=mm(route.GetPosition()), width=k.ToMM(route.GetWidth(layer))))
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
                                  net=zone.GetNetname(), at=mm(zone.GetPosition()), outline=outline,
                                  filled=zone.IsFilled(), rings=polygons(zone.GetFilledPolysList(layer))))
    return dict(version=k.GetBuildVersion(), layers=[k.LayerName(i) for i in layers], items=items)


if __name__ == "__main__":
    print(json.dumps(read(sys.argv[1])))

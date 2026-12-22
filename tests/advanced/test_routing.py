"""合成几何做正负对照，不依赖工程或 pcbnew。"""
import re
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/kicad-pcb-review/scripts"))
from check_routing import analyze


def line(uid, a, b, net="DATA", layer="B.Cu", width=.16):
    return dict(uid=uid, kind="line", net=net, layer=layer, width=width, start=a, end=b)


def copper(uid, x1, x2, net="GND", layer="In2.Cu", **opts):
    item = dict(kind="zone", layer=layer, net=net, uid=uid, filled=True,
                rings=[[[[x1, -1], [x2, -1], [x2, 1], [x1, 1]], []]])
    return dict(item, **opts)


def scan(*objects, signals=None):
    return analyze(dict(layers=["B.Cu", "In2.Cu"], items=objects), .1, .3,
                   re.compile(signals) if signals else None, {"B.Cu": "In2.Cu"})


class Routing(unittest.TestCase):
    def test_endpoint_and_parallel(self):
        a = line("a", (0, 0), (2, 0))
        b = line("b", (1.5, .24), (.5, .24))
        rows = scan(a, b)["findings"]
        self.assertEqual(rows[0]["kind"], "same_net_gap")
        self.assertAlmostEqual(rows[0]["gap_mm"], .08)
        self.assertAlmostEqual(rows[1]["parallel_mm"], 1)
        end = line("end", (2.23, 0), (3, .77))
        self.assertAlmostEqual(scan(a, end)["findings"][0]["gap_mm"], .07)
        self.assertFalse(scan(a, dict(end, net="OTHER"))["findings"])
        self.assertFalse(scan(a, dict(end, layer="In2.Cu"))["findings"])
        self.assertFalse(scan(a, end, copper("pad", 1.9, 2.4, "DATA", "B.Cu", kind="pad", mounted=False))["findings"])

    def test_acute_branch_in_middle(self):
        spine = line("main", (0, 0), (2, 0))
        branch = line("tap", (1, 0), (1.5, .5))
        joint, = scan(spine, branch)["findings"]
        self.assertEqual((joint["kind"], joint["angle_deg"]), ("acute_joint", 45))
        self.assertFalse(scan(spine, dict(branch, end=(1, .5)))["findings"])

    def test_split_and_trace_projection(self):
        a = line("a", (0, 0), (6, 0))
        b = line("b", (3, -1), (3, 1), "IRQ", "In2.Cu")
        data = scan(a, b, copper("l", -1, 2), copper("r", 4, 7, "CORE"), signals="DATA")
        p, = data["profiles"]
        self.assertEqual(p["zone_mm"], {"GND": 2, "CORE": 2})
        self.assertEqual(p["outside_zones_mm"], 2)
        self.assertEqual(p["boundary_hits"], 2)
        self.assertEqual(p["projected_tracks"], [("IRQ", 3, 0)])
        self.assertTrue(scan(a, signals="DATA")["incomplete"])
        self.assertTrue(scan(a, copper("l", 0, 6, filled=False), signals="DATA")["incomplete"])

    def test_inductor_and_own_escape(self):
        a = copper("a", -2, -1, "A", "B.Cu", kind="pad", owner="p", ref="L1", at=(-1.5, 0), mounted=True)
        b = copper("b", 1, 2, "B", "B.Cu", kind="pad", owner="p", ref="L1", at=(1.5, 0), mounted=True)
        wire = line("route", (0, -2), (0, 2))
        self.assertEqual(scan(a, b, wire)["counts"], {"magnetic_gap": 1})
        self.assertFalse(scan(a, b, dict(wire, net="A"))["findings"])
        self.assertFalse(scan(a, b, dict(wire, layer="In2.Cu"))["findings"])

"""构造最小正负对照，检查铜缝、开窗和不同层的计数边界。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/kicad-pcb-review/scripts"))
from check_clearance import analyze


def copper(uid, x, y, width, height, **fields):
    shell = [(x, y), (x+width, y), (x+width, y+height), (x, y+height)]
    return dict(dict(uid=uid, layer="F.Cu", kind="pad", rings=[(shell, [])], net="A"), **fields)


def scan(*items):
    return analyze(dict(items=items, layers=["F.Cu", "B.Cu"]), .10, .10)


class Clearances(unittest.TestCase):
    def test_self_slot_inside_single_fill(self):
        z = copper("zone", 0, 0, 2, 2, kind="zone", filled=True)
        z["rings"][0][1].append([(.3, .2), (.3, 1.6), (.31, 1.6), (.31, .2)])
        hits = scan(z)["findings"]
        self.assertTrue(any(f["kind"] == "merged_gap" and f["gap_mm"] == .01 for f in hits))
        self.assertTrue(scan(dict(z, filled=False))["incomplete"])

    def test_branch_and_covered_gap(self):
        pad = copper("pad", 0, 0, 1, 1)
        trace = dict(uid="track", kind="line", start=(.3, 1.13), end=(1.5, 1.13),
                     net="A", width=.17, layer="F.Cu")
        data = scan(pad, trace)
        self.assertIn("object_gap", data["counts"])
        self.assertIn("merged_gap", data["counts"])
        self.assertFalse(scan(pad, dict(trace, layer="B.Cu"))["findings"])
        self.assertFalse(scan(pad, trace, copper("join", -.1, -.1, 2, 2, kind="zone", filled=True))["findings"])

    def test_expansion_and_tented_via(self):
        pad = copper("pad", 0, 0, 1, 1, mask_margin=.05)
        via = dict(uid="v", kind="via", net="B", at=(1.31, .5), width=.35, layer="F.Cu")
        hit, = scan(pad, via)["findings"]
        self.assertEqual((hit["kind"], hit["gap_mm"]), ("mask_via", .085))
        self.assertFalse(scan(dict(pad, mask_margin=0), via)["findings"])
        self.assertIn("mask_via", scan(pad, dict(via, net="A"))["counts"])

    def test_bridge_threshold_and_other_copper(self):
        a = copper("a", 0, 0, 1, 1, mask_margin=.05)
        b = copper("b", 1.2, 0, 1, 1, mask_margin=.05, net="B")
        self.assertFalse(scan(a, b)["findings"])
        self.assertIn("mask_bridge", scan(a, dict(b, mask_margin=.06))["counts"])
        self.assertIn("mask_other_copper", scan(a, copper("z", 1.12, 0, 1, 1, net="B"))["counts"])

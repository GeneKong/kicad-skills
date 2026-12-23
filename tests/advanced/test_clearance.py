"""构造最小正负对照，检查铜缝、开窗和不同层的计数边界。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/kicad-pcb-review/scripts"))
from check_clearance import analyze
from check_guards import inspect
from audit_spacing import audit


def copper(uid, x, y, width, height, **fields):
    shell = [(x, y), (x+width, y), (x+width, y+height), (x, y+height)]
    return dict(dict(uid=uid, layer="F.Cu", kind="pad", rings=[(shell, [])], net="A"), **fields)


def scan(*items):
    return analyze(dict(items=items, layers=["F.Cu", "B.Cu"]), .10, .10)


class Clearances(unittest.TestCase):
    def test_spacing_target_and_approved_minimum(self):
        p = copper("p", 0, 0, 1, 1, mask_margin=0)
        b = copper("b", 1.15, 0, 1, 1, net="B")
        data = dict(items=[p, b], layers=["F.Cu", "B.Cu"])
        self.assertFalse(audit(data)["findings"])
        data["items"][1] = copper("b", 1.14999, 0, 1, 1, net="B")
        self.assertEqual(audit(data)["counts"], {"copper": 1, "mask_other_copper": 1})
        self.assertFalse(audit(data, .1)["findings"])
        data["items"][1] = dict(b, layer="B.Cu")
        self.assertFalse(audit(data)["findings"])

    def test_same_net_via_and_insufficient_coverage(self):
        p = copper("p", 0, 0, 1, 1, mask_margin=0)
        v = dict(kind="via", uid="v", net="A", layer="F.Cu", at=(1.32,.5), width=.4)
        r = audit(dict(items=[p, v], layers=["F.Cu"], incomplete=[["mask graphic"]]))
        self.assertEqual(r["counts"]["same_pad_via"], 1)
        self.assertNotIn("copper", r["counts"])
        self.assertTrue(r["incomplete"])

    def test_guard_via_limits_and_missing_reference(self):
        guard = copper("z", 0, 0, 1, 1, kind="zone", name="edge", filled=True)
        plane = dict(guard, layer="In1.Cu", uid="g")
        via = dict(kind="via", net="A", at=(.95, .5), width=.4, uid="v", layer="F.Cu")
        other = copper("p", 1.4, 0, 1, 1, net="B")
        data = dict(items=[guard, plane, via, other, dict(via, layer="In1.Cu")])
        args = (data, "F.Cu", "In1.Cu", "A", ["edge"])
        self.assertTrue(inspect(*args, .3)[0]["review"])
        self.assertFalse(inspect(*args, .2)[0]["review"])
        data["items"].pop()
        self.assertEqual(inspect(*args, .2)[0]["unanchored_parts"], 1)

    def test_npth_and_compound_pin(self):
        a = copper("a", 0, 0, 1, 1, owner="u", pin="1", mask_margin=0)
        b = copper("b", .7, 0, 1, .4, owner="u", pin="1", mask_margin=0)
        self.assertEqual(scan(a, b)["compound_openings"], [["F.Cu", "a", "b"]])
        self.assertIn("mask_bridge", scan(a, dict(b, owner="v"))["counts"])
        self.assertIn("mask_bridge", scan(a, dict(b, pin="2"))["counts"])
        h = dict(uid="hole", kind="npth", net="", at=(1.25, .5), width=.4, layer="F.Cu", mask_margin=0)
        self.assertEqual(scan(a, h)["counts"], {"mask_bridge": 1, "mask_other_copper": 1})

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

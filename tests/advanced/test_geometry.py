"""Geometry tests use small analytic shapes. No board files required."""

import math
from pathlib import Path
import sys
import unittest

import shapely as sh

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills/kicad-pcb-review/scripts"))
from check_geometry import analyze, arguments
from copper import walk
from geometry import aisle, common_arc


def rect(x, y, u, v):
    return [[[(x, y), (u, y), (u, v), (x, v)], []]]


def line(uid, a, b, **props):
    return dict(dict(uid=uid, layer="F.Cu", kind="line", start=a, end=b, width=0.1, net="A"), **props)


def zone(uid, layer, rings):
    return dict(layer=layer, kind="zone", uid=uid, net="A", rings=rings,
                filled=True, outline=rings, at=(0, 0))


def report(items, *opts):
    return analyze({"version": "test", "items": items, "layers": ["F.Cu", "In1.Cu", "B.Cu"]},
                   arguments(["test.kicad_pcb", *opts]))


def kinds(items, *opts):
    return {row["kind"] for row in report(items, *opts)["findings"]}


class Routes(unittest.TestCase):
    def test_reverse_and_partial(self):
        first = line("a", (0, 0), (3, 0))
        self.assertIn("duplicate", kinds([first, line("b", (3, 0), (0, 0))]))
        self.assertIn("overlap", kinds([first, line("b", (1, 0), (4, 0))]))

    def test_arc(self):
        arc = line("a", (-1, 0), (1, 0), kind="arc", mid=(0, 1), center=(0, 0))
        self.assertIn("crossing", kinds([arc, line("b", (0, 0), (0, 2))]))
        other = dict(arc, uid="c", start=(1, 0), end=(0, 1), mid=(0.6, 0.8))
        self.assertAlmostEqual(common_arc(arc, other)[0], math.pi / 2)
        self.assertIn("overlap", kinds([arc, other]))

    def test_arc_wrap(self):
        a = line("a", (0, 1), (0, -1), kind="arc", center=(0, 0), mid=(1, 0))
        b = dict(a, start=(1, 0), mid=(0.6, 0.8), end=(0, 1))
        self.assertAlmostEqual(common_arc(a, b)[0], math.pi / 2)
        self.assertEqual(common_arc(a, dict(a, mid=(-1, 0)))[0], 0)

    def test_tangent_angle(self):
        arc = line("a", (-1, 0), (1, 0), kind="arc", mid=(0, 1), center=(0, 0))
        self.assertNotIn("acute_joint", kinds([arc, line("b", (1, 0), (0, 0))]))

    def test_layer_and_joint(self):
        main = line("a", (-1, 0), (1, 0))
        self.assertNotIn("crossing", kinds([main, line("b", (0, -1), (0, 1), layer="B.Cu")]))
        tap = line("b", (0, 0), (0, 1))
        self.assertNotIn("multiway", kinds([main, tap]))
        self.assertIn("multiway", kinds([main, tap, line("c", (0, 0), (0, -1))]))
        self.assertIn("different_net_touch", kinds([main, dict(tap, net="B")]))


class Packages(unittest.TestCase):
    def test_gap(self):
        pad = dict(kind="pad", owner="f", mounted=True, uid="a", layer="F.Cu",
                   net="A", at=(0, 0), rings=rect(-0.25, -0.25, 0.25, 0.25))
        other = dict(pad, uid="b", at=(2, 0), rings=rect(1.75, -0.25, 2.25, 0.25))
        path = line("t", (1, -1), (1, 1))
        self.assertIn("gap_intrusion", kinds([pad, other, path]))
        result = kinds([pad, other, dict(path, layer="B.Cu")])
        self.assertIn("gap_projection", result)
        self.assertNotIn("gap_intrusion", result)

    def test_rotated(self):
        a = dict(at=(0, 0), shape=sh.Point(0, 0).buffer(0.3))
        b = dict(at=(2, 2), shape=sh.Point(2, 2).buffer(0.3))
        gap = aisle(a, b)
        self.assertTrue(gap.covers(sh.Point(1, 1)))
        self.assertFalse(gap.covers(sh.Point(1, 0)))

    def test_courts(self):
        court = dict(uid="a", owner="a", layer="F.Cu", at=(0, 0), kind="court", rings=rect(0, 0, 2, 2))
        second = dict(court, uid="b", owner="b", rings=rect(1, 0, 3, 2))
        pad = dict(court, uid="c", kind="pad", mounted=True, rings=rect(1, 0, 2.5, 1), net="A")
        self.assertTrue({"court_overlap", "pad_outside_court", "foreign_pad_in_court"}
                        <= kinds([court, second, pad]))
        self.assertIn("empty_court", kinds([dict(court, rings=[])]))


class Copper(unittest.TestCase):
    def test_missing_fill(self):
        z = zone("z", "F.Cu", rect(0, 0, 5, 5))
        self.assertIn("missing_fill", kinds([dict(z, filled=False)]))

    def test_outline_and_copper(self):
        tri = [[[(0, 0), (5, 0), (2, 2)], []]]
        self.assertTrue({"outline_tip", "copper_tip"} <= kinds([zone("z", "F.Cu", tri)]))

    def test_neck(self):
        shapes = rect(0, 0, 2, 2) + rect(4, 0, 6, 2) + rect(1, 0.95, 5, 1.05)
        self.assertIn("neck", kinds([zone("z", "F.Cu", shapes)], "--neck-mm", "0.4"))

    def test_missing_plane_preserves_geometry(self):
        item = line("t", (0, 0), (1, 0))
        data = report([item, dict(item, uid="u")], "--return-net", "A",
                      "--reference", "In1.Cu", "--limit-mm", "3")
        self.assertEqual(data["by_kind"]["incomplete"]["missing_reference_fill"], 1)
        self.assertEqual(data["by_kind"]["review"]["duplicate"], 1)

    def test_grid_around_slot(self):
        copper = sh.box(0, 0, 6, 3) - sh.box(2, -1, 4, 2)
        _, distance, missed = walk(copper, [sh.Point(0, 0)], 0.25)
        self.assertGreater(distance, 9)
        self.assertEqual(missed, 0)

    def test_slot_thinner_than_grid(self):
        copper = sh.box(0, 0, 6, 3) - sh.box(2.02, -1, 2.08, 2.9)
        _, distance, missed = walk(copper, [sh.Point(0, 0)], 0.1)
        self.assertAlmostEqual(distance, 11.8)
        self.assertEqual(missed, 0)

    def test_landing_requires_reference(self):
        opts = ("--return-net", "A", "--reference", "In1.Cu", "--limit-mm", "3")
        via = dict(kind="via", barrel=True, layer="F.Cu", net="A", uid="v", at=(1, 1), width=0.4)
        data = [via, zone("top", "F.Cu", rect(0, 0, 5, 5)),
                zone("ref", "In1.Cu", rect(0, 0, 5, 5))]
        self.assertIn("no_direct_anchor", kinds(data, *opts))
        checked = kinds(data + [dict(via, layer="In1.Cu")], *opts)
        self.assertIn("long_grid_path", checked)
        self.assertNotIn("no_direct_anchor", checked)

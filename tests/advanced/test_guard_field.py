"""用平行板解析解、互易性与面积去重验证局部电容筛查。"""
from pathlib import Path
import sys
import unittest

import numpy as np
import shapely as sh

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/kicad-pcb-review/scripts"))
from guard_field import capacitance, overlaps, section


class Field(unittest.TestCase):
    def test_periodic_plate(self):
        box = (0, 0, 1, 1)
        c = capacitance({"A": sh.box(*box)}, box, ["A"], .05, .1, 4, .035)
        self.assertAlmostEqual(c[0, 0], 8.8541878128*4/.1, places=6)

    def test_shield(self):
        items = [dict(net=net, kind="pad", shape=sh.box(x, 0, x+.3, 1))
                 for net, x in [("A", 0), ("B", .8)]]
        items.append(dict(net="G", name="guard", filled=True, kind="zone", shape=sh.box(.45, 0, .65, 1)))
        a, b = section(items, "guard", ["A", "B"], .05, .1, 4, .035, margin=.5)
        np.testing.assert_allclose(b, b.T)
        self.assertGreater(b[0, 0], a[0, 0])
        self.assertLess(a[0, 1], b[0, 1])
        self.assertLess(b[0, 1], 0)

    def test_unique_area(self):
        pad = dict(kind="pad", net="P", shape=sh.box(0, 0, 1, 1))
        zone = dict(kind="zone", net="P", shape=sh.box(0, 0, 3, 1))
        other = dict(kind="pad", net="Q", shape=sh.box(.5, 0, 2, 1))
        layers = {"F": [pad, zone], "I": [pad, other, other]}
        (_, area, values), = overlaps(layers, {"F": [("I", .1, 4)]})
        self.assertEqual(area, 2)
        self.assertAlmostEqual(values["I", "Q"], 8.8541878128*40)

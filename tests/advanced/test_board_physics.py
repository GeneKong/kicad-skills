"""核对可解析的薄板热平衡、直线电阻及矩阵互易性。"""
from pathlib import Path
import sys
import unittest

import numpy as np
import shapely as sh

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/kicad-pcb-review/scripts"))
from board_physics import strip, sheet, thermal


class Physics(unittest.TestCase):
    def test_strip(self):
        self.assertAlmostEqual(strip(10, .2, 35, 20)[0], 24.628571, places=5)
        self.assertGreater(strip(10, .2, 35, 85)[0], strip(10, .2, 35, 20)[0])
        self.assertIsNone(strip(.1, .2, 35, 20)[1])

    def test_uniform_heating(self):
        box = sh.box(0, 0, 10, 10)
        layers = {"F": [dict(kind="pad", shape=box, mounted=True, ref="U1")]}
        t, summary = thermal(box, layers, {"F":35}, 1, {"U1":.01}, 25, 10, .5)
        np.testing.assert_allclose(t, 30, atol=1e-7)
        self.assertAlmostEqual(summary["loss_W"], .01)
        with self.assertRaises(ValueError):
            thermal(box, layers, {"F":35}, 1, {"U2":1}, 25, 10, .5)

    def test_sheet_reciprocity_and_boundary(self):
        poly = sh.box(0, 0, 5, 2)
        ports = [[(.5,1,.1)], [(4,1.5,.1)], [(4,.5,.1)]]
        m = sheet(poly, ports, 18, 20, .12)
        self.assertTrue(np.all(np.linalg.eigvalsh(m) > 0))
        np.testing.assert_allclose(m, m.T, atol=1e-8)
        self.assertAlmostEqual(m[0,0]/m[1,1], 1, delta=.02)
        np.testing.assert_allclose(sheet(poly, ports, 36, 20, .12), m/2)
        with self.assertRaises(ValueError):
            sheet(poly, [ports[0], [(0,0,.1)]], 35, 20, .2)

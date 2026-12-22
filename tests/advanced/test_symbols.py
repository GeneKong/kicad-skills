"""Minimal, intentionally artificial schematic fragments for geometry tests."""

from pathlib import Path
import sys
import tempfile
import unittest

import sexpdata as sx

TOOLS = Path(__file__).resolve().parents[2] / "skills/kicad-schematic-design/scripts"
sys.path.insert(0, str(TOOLS))
from check_symbols import inspect, screen, transform
from group_revisions import group


LIB = '''(lib_symbols (symbol "Demo:Block"
  (symbol "Block_0_0" (rectangle (start -1 -1) (end 1 1)))
  (symbol "Block_1_1"
    (pin input line (at -3 0 0) (length 2) (number "1"))
    (pin input line (at 0 3 270) (length 2) (hide yes) (number "2")))
  (symbol "Block_2_1" (pin output line (at 3 0 180) (length 2) (number "3")))
  (symbol "Block_1_2" (pin input line (at 0 -3 90) (length 2) (number "4")))))'''


def symbol(x=10, y=10, angle=0, extra=""):
    return f'''(symbol (lib_id "Demo:Block") (at {x} {y} {angle})
                (unit 1) (property "Reference" "U1") {extra})'''


def wire(a, b):
    return f"(wire (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]})))"


def check(items):
    doc = sx.loads(f"(kicad_sch {LIB} {items})")
    return screen(doc, "root", 0.01)


class Symbols(unittest.TestCase):
    def test_overlap_and_touch(self):
        hits = check(symbol() + symbol(11))["candidates"]
        self.assertEqual(hits[0]["kind"], "body_overlap")
        self.assertEqual(check(symbol() + symbol(12))["candidates"], [])

    def test_wire_through_body(self):
        hits = check(symbol() + wire((10, 5), (10, 15)))["candidates"]
        self.assertEqual([h["kind"] for h in hits], ["wire_through_body"])

    def test_legal_joins(self):
        data = check(symbol() + wire((5, 10), (7, 10)) + wire((7, 10), (7, 13)))
        self.assertEqual(data["coverage"]["visible_pin_stems"], 1)
        self.assertEqual(data["candidates"], [])

    def test_short_and_reversed_overlap(self):
        self.assertFalse(check(symbol() + wire((7, 10), (7.005, 10)))["candidates"])
        hits = check(symbol() + wire((8, 10), (6, 10)))["candidates"]
        self.assertEqual(hits[0]["pin"], "1")
        self.assertAlmostEqual(hits[0]["length_mm"], 1)

    def test_rotation_then_mirror(self):
        for angle, axis, expected in [(90, "x", (8, 11)), (270, "y", (8, 11))]:
            project = transform(sx.loads(symbol(angle=angle, extra=f"(mirror {axis})")))
            self.assertEqual(project((1, 2)), expected)
        s = symbol(angle=90, extra="(mirror x)")
        self.assertEqual(check(s + wire((10, 7), (10, 8)))["candidates"][0]["pin"], "1")
        self.assertFalse(check(s + wire((10, 12), (10, 13)))["candidates"])

    def test_unit_and_style(self):
        s = symbol(extra='(instances (project "test" (path "/root" (reference "U2") (unit 2))))')
        hits = check(s + wire((13, 10), (12, 10)))["candidates"]
        self.assertEqual((hits[0]["ref"], hits[0]["pin"]), ("U2", "3"))
        alt = symbol(extra="(body_style 2)")
        self.assertEqual(check(alt + wire((10, 13), (10, 12)))["candidates"][0]["pin"], "4")

    def test_shared_child(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            child = symbol(extra='''(instances (project "test"
                (path "/root/a" (reference "U1") (unit 1))
                (path "/root/b" (reference "U2") (unit 2))))''')
            leaf = f"(kicad_sch {LIB} {child} {wire((12, 10), (13, 10))})"
            (base / "leaf.kicad_sch").write_text(leaf, encoding="utf-8")
            instances = "".join(f'''(sheet (uuid {name}) (property "Sheetname" "{name}")
                (property "Sheetfile" "leaf.kicad_sch")
                (instances (project "test" (path "/root" (page "{n}")))))'''
                for name, n in [("a", 2), ("b", 3)])
            root = base / "root.kicad_sch"
            root.write_text(f"(kicad_sch (uuid root) {instances})", encoding="utf-8")
            report = inspect(root, 0.01)
            self.assertEqual(report["candidate_count"], 1)
            self.assertEqual(report["pages"][2]["candidates"][0]["ref"], "U2")

    def test_no_coverage(self):
        self.assertEqual(check(symbol().replace("Demo:Block", "Missing"))["incomplete"][0]["kind"],
                         "unresolved_symbol")


class Revisions(unittest.TestCase):
    def test_merge_minor_and_draft(self):
        log = [dict(version=v, date=f"2025-01-0{i}", change=msg)
               for i, (v, msg) in enumerate([("RevB", "Initial"), ("RevB.1", "Move input"),
                   ("RevB.2 Draft 1", "Add note"), ("RevB.2", "Move input"), ("RevC", "New option")], 1)]
        result = group(log)
        self.assertEqual([r["revision"] for r in result], ["RevB", "RevC"])
        self.assertEqual(result[0]["changes"], ["Initial", "Move input", "Add note"])
        self.assertEqual(result[0]["sources"], log[:4])
        self.assertEqual(result[0]["date"], "2025-01-04")

    def test_unsorted_rejected(self):
        with self.assertRaises(ValueError):
            group([dict(version="RevB", date=d, change="Test") for d in ("2025-01-02", "2025-01-01")])

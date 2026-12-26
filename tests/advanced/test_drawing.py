"""Synthetic source and rendered drawing tests."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from reportlab.pdfgen import canvas

TOOLS = Path(__file__).resolve().parents[2] / "skills/kicad-schematic-design/scripts"
sys.path.insert(0, str(TOOLS))
from check_sheets import inspect


def sheet(name, page, pin=""):
    return f'''(sheet (property "Sheetname" "{name}") (property "Sheetfile" "{name}.kicad_sch")
                {pin} (instances (project "example" (path "/root" (page "{page}")))))'''


def wire(x, y, u, v):
    return f"(wire (pts (xy {x} {y}) (xy {u} {v})))"


class Sheets(unittest.TestCase):
    def check(self, circuit="", history="", last=4, shape="input", first=1):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            a = sheet("A", 2, '(pin "OUT" output (at 0 1 0))')
            b = sheet("B", 3, '(pin "IN" input (at 1 2 0))')
            rev = sheet("History", last)
            docs = {
                "root": f'(uuid root) (sheet_instances (path "/" (page "{first}"))) {a} {b} {rev} {circuit}',
                "A": '(hierarchical_label "OUT" (shape output))',
                "B": f'(hierarchical_label "IN" (shape {shape}))',
                "History": history,
            }
            for name, body in docs.items():
                (folder / (name + ".kicad_sch")).write_text(f"(kicad_sch {body})", encoding="utf-8")
            return inspect(folder / "root.kicad_sch", "History", 1)

    def test_cross_without_junction(self):
        cross = wire(0, 1, 2, 1) + wire(1, 0, 1, 2)
        self.assertFalse(self.check(cross)["direct_groups"])
        result = self.check(cross + "(junction (at 1 1))")
        self.assertEqual(result["direct_groups"], [[["A", "OUT"], ["B", "IN"]]])
        self.assertEqual([x["kind"] for x in result["findings"]], ["multiway"])

    def test_connected_and_revision(self):
        connected = wire(0, 1, 1, 1) + wire(1, 1, 1, 2)
        self.assertEqual(self.check(connected)["findings"], [])
        result = self.check(connected, history=wire(3, 0, 4, 0), first=7, shape="output")
        self.assertEqual({x["kind"] for x in result["findings"]},
                         {"port_mismatch", "revision_not_last", "electrical_revision_page"})

    def test_wire_errors(self):
        result = self.check(wire(0, 0, 2, 0) + wire(3, 0, 1, 0) + wire(0.5, 1, 1, 0))
        self.assertTrue({"off_grid", "diagonal", "wire_overlap"} <= {x["kind"] for x in result["findings"]})

    def test_bus_endpoints_and_crossing(self):
        def bus(x, y, u, v):
            return wire(x, y, u, v).replace("(wire ", "(bus ")

        # 两层在端点相遇也不应合并，斜向入口允许落到主干中段。
        mixed = wire(0, 1, 1, 1) + bus(1, 1, 1, 2)
        self.assertFalse(self.check(mixed)["bus_groups"])
        self.assertFalse(self.check(mixed)["direct_groups"])
        trunk = bus(0, 1, 3, 1) + bus(3, 1, 3, 2) + bus(3, 2, 1, 2)
        for entry in ("(at 1 0) (size 1 1)", "(at 2 1) (size -1 -1)"):
            result = self.check(trunk + wire(0, 0, 1, 0) + f"(bus_entry {entry})")
            self.assertEqual(result["bus_groups"], [[["A", "OUT"], ["B", "IN"]]])
            self.assertEqual(result["findings"], [])
        broken = self.check(trunk + "(bus_entry (at 1 0) (size 1 1))" + bus(0, 1, 1, 1))
        self.assertEqual({x["kind"] for x in broken["findings"]}, {"bus_entry_mismatch", "bus_overlap"})

    def test_page_order_unknown(self):
        self.assertEqual(self.check(last="end")["incomplete"][0]["kind"], "ambiguous_page_order")

    def test_document_only(self):
        result = self.check(history='(global_label "ALERT")')
        self.assertIn("electrical_revision_page", [o["kind"] for o in result["findings"]])

    def test_note_counts(self):
        result = self.check('(text "[CALC] Divider") (text_box "[LAYOUT] Return path")')
        self.assertEqual(result["root_notes"]["[CALC]"], 1)
        self.assertEqual(result["root_notes"]["[LAYOUT]"], 1)
        self.assertEqual(result["root_notes"]["[LOGIC]"], 0)


class Drawing(unittest.TestCase):
    def run_pdf(self, *args, collision=False, links=True, text=True, mono=False, link_box=(10, 10, 40, 25)):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "review.pdf"
            c = canvas.Canvas(str(path), pagesize=(360, 216))
            for i, title in enumerate(("Overview", "Revision History")):
                c.bookmarkPage(str(i))
                if links or i == 0:
                    c.linkRect("", str(1 - i), link_box, relative=0)
                if text:
                    c.drawString(50, 160, title)
                    c.drawString(50, 160, title)
                    if collision:
                        c.drawString(55, 160, "BUS")
                c.setStrokeColorRGB(0, 0 if mono else 0.6, 0)
                c.line(40, 164 if collision else 125, 190, 164 if collision else 125)
                c.showPage()
            c.save()
            before = path.read_bytes()
            p = subprocess.run([sys.executable, "-B", TOOLS / "check_pdf.py", path, *args], capture_output=True)
            self.assertEqual(before, path.read_bytes())
            self.assertTrue(p.stdout, p.stderr)
            return p.returncode, json.loads(p.stdout)

    def test_clean_deduplicated(self):
        code, data = self.run_pdf("--overview", "--size-mm", "127", "76.2", "--last-title", "Revision History")
        self.assertEqual(code, 0, data)
        self.assertEqual(data["pages"][0]["destinations"], [2])
        self.assertGreater(data["pages"][0]["repeated_words"], 0)

    def test_size_navigation_and_missing_heading(self):
        code, data = self.run_pdf("--overview", "--last-title", "Amendments", "--size-mm", "100", "90", links=False)
        self.assertEqual(code, 1)
        self.assertEqual(data["missing_links"], [[2, 1]])
        self.assertEqual({h["kind"] for h in data["pages"][1]["candidates"]},
                         {"sheet_size", "missing_last_title"})

    def test_collisions_without_text_in_report(self):
        code, data = self.run_pdf(collision=True)
        self.assertEqual(code, 1)
        self.assertNotIn("BUS", str(data))
        self.assertEqual({h["kind"] for h in data["pages"][0]["candidates"]},
                         {"text_overlap", "green_through_text"})

    def test_incomplete_and_mono(self):
        self.assertEqual(self.run_pdf(text=False)[0], 2)
        self.assertEqual(self.run_pdf(mono=True)[0], 2)
        self.assertEqual(self.run_pdf("--strokes", "all", mono=True)[0], 0)

    def test_link_must_be_visible(self):
        for rect in ((10, 10, 10, 10), (500, 500, 530, 530)):
            code, data = self.run_pdf("--overview", link_box=rect)
            self.assertEqual(code, 1)
            self.assertEqual(data["broken_links"], 2)

    def test_crop_collision_to_region(self):
        code, data = self.run_pdf("--region-mm", "0", "0", "17.75", "50", collision=True)
        self.assertEqual(code, 0, data)

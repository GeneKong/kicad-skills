"""Exercise the PDF tools using generated pages and a tiny synthetic typeface."""

from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas
import pikepdf as pk

TOOLS = Path(__file__).resolve().parents[2] / "skills/kicad-schematic-design/scripts"
sys.path.insert(0, str(TOOLS))
from mark_pdf import build, candidates, changes
from check_symbols import bind_pdf
from pdf_common import digest, structure
from subset_fonts import name_key, reduced, shrink


def drawing(version):
    buf = BytesIO()
    c = Canvas(buf, pagesize=(360, 216))
    for n in range(2):
        c.bookmarkPage(str(n))
        c.addOutlineEntry(f"Sheet {n + 1}", str(n))
        c.linkRect("", str(1 - n), (10, 12, 25, 28), relative=0)
        c.drawString(120, 100, version)
        c.showPage()
    c.save()
    return buf.getvalue()


def typeface(restriction=0):
    fb = FontBuilder(1000, isTTF=True)
    order = [".notdef"] + [f"g{n}" for n in range(1, 80)]
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({32 + n: item for n, item in enumerate(order[1:])})
    paths = {}
    for i, name in enumerate(order):
        pen = TTGlyphPen(None)
        pen.moveTo((0, 0))
        pen.lineTo((200 + i, 700))
        pen.lineTo((500, 0))
        pen.closePath()
        paths[name] = pen.glyph()
    fb.setupGlyf(paths)
    fb.setupHorizontalMetrics({name: (550, 0) for name in order})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "Example", "styleName": "Regular", "psName": "Example-Regular"})
    fb.setupOS2(fsType=restriction)
    fb.setupPost()
    buf = BytesIO()
    fb.save(buf)
    return buf.getvalue()


class Fonts(unittest.TestCase):
    def test_gid_retention(self):
        ttf = typeface()
        collection = TTCollection()
        collection.fonts = [TTFont(BytesIO(ttf))]
        ttc = BytesIO()
        collection.save(ttc)
        for program in (ttf, ttc.getvalue()):
            compact, reason = reduced(program, {"example"}, {0, 7, 22})
            self.assertIsNone(reason)
            self.assertLess(len(compact), len(program))
            font = TTFont(BytesIO(compact))
            self.assertEqual(font["glyf"][font.getGlyphName(22)].coordinates[1][0], 222)

    def test_restricted_and_invalid(self):
        for flag in (2, 256, 512):
            self.assertIsNone(reduced(typeface(flag), {"example"}, {0, 1})[0])
        self.assertIsNone(reduced(typeface(), {"example"}, {200})[0])
        self.assertIsNone(reduced(typeface(), {"another"}, {0})[0])
        self.assertNotEqual(name_key("示例甲"), name_key("示例乙"))

    def test_no_compatible_program(self):
        self.assertIsNone(shrink(drawing("A"))[0])


class Markup(unittest.TestCase):
    def setUp(self):
        self.old, self.normal = drawing("Previous"), drawing("Current")
        self.item = dict(id="01A", message="Example change", confirmed=True, page=1, box_mm=[38, 34, 72, 45])
        self.index = dict(baseline_sha256=digest(self.old), source_sha256=digest(self.normal), changes=[self.item])
        self.report = dict(source_sha256=digest(self.normal), incomplete=[], pages=[
            dict(page=2, candidates=[dict(kind="pin_wire_overlap", boxes_mm=[[44, 39, 51, 39]])])])

    def test_separate_outputs(self):
        solid, labels, gaps = build(self.normal, changes(self.index, self.old), False)
        self.assertEqual(labels, {1: ["D-01A"]})
        self.assertFalse(gaps)
        frames, _ = candidates([self.report])
        dashed, labels, gaps = build(self.normal, frames, True)
        self.assertEqual(labels, {2: ["R-02-01"]})
        self.assertFalse(gaps)
        for out, code, absent in [(solid, "D-01A", "R-02-01"), (dashed, "R-02-01", "D-01A")]:
            self.assertEqual(structure(out), structure(self.normal))
            text = "".join(p.extract_text() for p in PdfReader(BytesIO(out)).pages)
            self.assertIn(code, text)
            self.assertNotIn(absent, text)
            with self.assertRaises(ValueError):
                build(out, frames, True)

    def test_scale_and_page_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "test.pdf"
            file.write_bytes(self.normal)
            pages = [dict(page=n, size_mm=[127, 76.2]) for n in (1, 2)]
            self.assertEqual(bind_pdf(pages, file), digest(self.normal))
            with self.assertRaises(ValueError):
                bind_pdf(pages[:1], file)
            pages[0]["size_mm"] = [297, 210]
            with self.assertRaises(ValueError):
                bind_pdf(pages, file)

    def test_reject_wrong_baseline_or_unconfirmed(self):
        with self.assertRaises(ValueError):
            changes(self.index, self.normal)
        for wrong in [False, None, "yes"]:
            with self.assertRaises(ValueError):
                changes(dict(self.index, changes=[dict(self.item, confirmed=wrong)]), self.old)
        with self.assertRaises(ValueError):
            changes(dict(self.index, changes=[self.item, dict(self.item, message="Different")]), self.old)
        with self.assertRaises(pk.PdfError):
            changes(dict(self.index, baseline_sha256=digest(b"invalid")), b"invalid")

    def test_reject_bad_area(self):
        for update in [dict(page=9), dict(box_mm=[-1, 2, 10, 6]), dict(badge_mm=[42, 37, 59, 42])]:
            index = dict(self.index, changes=[dict(self.item, **update)])
            with self.assertRaises(ValueError):
                build(self.normal, changes(index, self.old), False)

    def test_stale_report_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "drawing.pdf"
            report = Path(directory) / "report.json"
            out = Path(directory) / "drawing_REVIEW.pdf"
            source.write_bytes(self.normal)
            cmd = [sys.executable, "-B", TOOLS / "mark_pdf.py", source, "--review", report]
            report.write_text(json.dumps(dict(self.report, source_sha256=digest(self.old))))
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
            self.assertFalse(out.exists())
            report.write_text(json.dumps(self.report))
            out.write_bytes(self.old)
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
            self.assertEqual(out.read_bytes(), self.old)
            self.assertEqual(source.read_bytes(), self.normal)

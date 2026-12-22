"""In-memory examples and CLI tests. No KiCad installation required."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILLS = Path(__file__).resolve().parents[1] / "skills"
sys.path.insert(0, str(SKILLS / "kicad-pcb-review" / "scripts"))
from inspect_tracks import Segment, inspect_layer


def netlist(pins=("1", "2"), names=("A", "B"), dnp="0"):
    return f"""<export><components>
      <comp ref="J1"><value>Header</value></comp>
      <comp ref="R1"><value>1k</value><property name="dnp"/>
        <variants><variant name="sample"><property name="dnp" value="{dnp}"/></variant></variants>
      </comp></components><nets>
      <net name="{names[0]}"><node ref="J1" pin="1"/><node ref="R1" pin="{pins[0]}"/></net>
      <net name="{names[1]}"><node ref="J1" pin="2"/><node ref="R1" pin="{pins[1]}"/></net>
      </nets></export>"""


BOM = "Refs,Value,Footprint,Qty,DNP\nR1,1k,Parts:Small,1,\n"
POS = "Ref,Val,Package,PosX,PosY,Rot,Side\nR1,1k,Small,1.2,-2.5,90,top\n"


class Tools(unittest.TestCase):
    def invoke(self, script, code, *inputs):
        with tempfile.TemporaryDirectory() as work:
            paths = []
            for i, content in enumerate(inputs):
                path = Path(work) / f"input {i}"
                path.write_text(content, encoding="utf-8")
                paths.append(path)
            tool = next(SKILLS.glob(f"*/scripts/{script}.py"))
            proc = subprocess.run([sys.executable, tool, *paths], capture_output=True)
            self.assertEqual(proc.returncode, code, proc.stderr)
            self.assertEqual([p.read_text(encoding="utf-8") for p in paths], list(inputs))
            if code != 2 or proc.stdout:
                return json.loads(proc.stdout)

    def test_order_independent(self):
        pair = '<node ref="J1" pin="1"/><node ref="R1" pin="1"/>'
        flipped = '<node ref="R1" pin="1"/><node ref="J1" pin="1"/>'
        self.invoke("compare_netlists", 0, netlist(), netlist().replace(pair, flipped))

    def test_swap_with_same_counts(self):
        result = self.invoke("compare_netlists", 1, netlist(), netlist(("2", "1")))
        self.assertEqual(result["before"], result["after"])
        self.assertEqual(len(result["changes"]["removed_groups"]), 2)
        self.assertEqual(len(result["changes"]["added_groups"]), 2)

    def test_rename_only(self):
        changes = self.invoke("compare_netlists", 1, netlist(), netlist(names=("X", "B")))["changes"]
        self.assertEqual([k for k, v in changes.items() if v], ["renamed_nets"])

    def test_variant_override(self):
        changes = self.invoke("compare_netlists", 1, netlist(), netlist(dnp="1"))["changes"]
        self.assertEqual(changes["components"][0]["ref"], "R1")

    def test_changed_pin_function(self):
        old = netlist().replace('pin="1"', 'pin="1" pinfunction="DIN"', 1)
        changes = self.invoke("compare_netlists", 1, old, old.replace("DIN", "VCC"))["changes"]
        self.assertEqual(changes["pin_definitions"][0]["pin"], ["J1", "1"])

    def test_invalid_netlists(self):
        for bad in (netlist(("1", "1")), "<export/>", "<broken"):
            self.invoke("compare_netlists", 2, netlist(), bad)

    def test_placement(self):
        self.invoke("check_assembly", 0, "\ufeff" + BOM, POS)
        result = self.invoke("check_assembly", 1, BOM, POS.replace("R1", "R2"))
        self.assertEqual(result["bom_only"], ["R1"])
        self.assertEqual(result["placement_only"], ["R2"])

    def test_placement_fields(self):
        result = self.invoke("check_assembly", 1, BOM, POS.replace("1k,Small", "2k,Large"))
        self.assertEqual({i["field"] for i in result["differences"]}, {"value", "package"})

    def test_invalid_assembly(self):
        for bad in (POS.replace("1.2", "nan"), POS + POS.splitlines()[1], "Ref\n"):
            self.invoke("check_assembly", 2, BOM, bad)
        for bad in (BOM.replace(",1,", ",2,"), BOM.replace(",1,", ",1,DNP")):
            self.invoke("check_assembly", 2, bad, POS)

    def test_truncated_csv(self):
        self.invoke("check_assembly", 2, BOM.rstrip() + '"', POS)

    def test_drc_coverage(self):
        report = dict(source="sample.kicad_pcb", kicad_version="10.0", ignored_checks=[],
                      included_severities=["error", "warning", "exclusion"],
                      violations=[], schematic_parity=[], unconnected_items=[])
        self.invoke("summarize_drc", 0, json.dumps(report))
        report["ignored_checks"] = ["example"]
        self.invoke("summarize_drc", 1, json.dumps(report))
        report["ignored_checks"] = []
        report["unconnected_items"] = [{"severity": "error", "type": "unconnected"}]
        result = self.invoke("summarize_drc", 1, json.dumps(report))
        self.assertEqual(result["groups"]["unconnected_items"][0]["count"], 1)
        report["included_severities"] = ["error"]
        result = self.invoke("summarize_drc", 2, json.dumps(report))
        self.assertIn("warning", result["missing_severities"])
        del report["schematic_parity"]
        self.invoke("summarize_drc", 2, json.dumps(report))


class Tracks(unittest.TestCase):
    def kinds(self, *pairs):
        segments = [Segment(a, b, "A", str(i)) for i, (a, b) in enumerate(pairs)]
        return [finding["kind"] for finding in inspect_layer(segments)]

    def test_collinear(self):
        line = ((0, 0), (0, 5))
        self.assertEqual(self.kinds(line, line[::-1]), ["duplicate"])
        self.assertEqual(self.kinds(line, ((0, 3), (0, 9))), ["overlap"])
        self.assertEqual(self.kinds(line, ((0, 5), (0, 9))), [])

    def test_intersections(self):
        line = ((-2, 0), (2, 0))
        self.assertEqual(self.kinds(line, ((1, 1), (-1, -1))), ["crossing"])
        self.assertEqual(self.kinds(line, ((0, 0), (0, 1))), [])
        self.assertEqual(self.kinds(line, ((0, 1), (0, 1))), ["zero_length"])

    def test_joint(self):
        rays = [((0, 0), p) for p in [(1, 0), (-1, 0), (0, 1), (0, -1)]]
        self.assertEqual(self.kinds(*rays[:3]), [])
        self.assertEqual(self.kinds(*rays), ["multiway"])

    def test_two_taps(self):
        main = ((-2, 0), (2, 0))
        self.assertEqual(self.kinds(main, ((0, 0), (0, 1)), ((0, -1), (0, 0))), ["multiway"])


if __name__ == "__main__":
    unittest.main()

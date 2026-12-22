"""Screen searchable schematic PDFs for collisions, sheet size and navigation."""

import argparse
import hashlib
from collections import Counter
import json
import math
from pathlib import Path

import pdfplumber
from pdfminer.pdfparser import PDFSyntaxError
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from shapely import LineString, STRtree, box


def destinations(reader, page, page_ids):
    """只解析文档内的跳转。外部链接和脚本动作不执行。"""
    targets = set()
    broken = 0
    for annotation in page.annotations or []:
        item = annotation.get_object()
        if item.get("/Subtype") != "/Link":
            continue
        target = item.get("/Dest")
        action = item.get("/A")
        if target is None and action:
            action = action.get_object()
            if action.get("/S") != "/GoTo":
                continue
            target = action.get("/D")
        rect = item.get("/Rect")
        crop = page.cropbox
        if (not rect or len(rect) != 4 or int(item.get("/F", 0)) & 34 or
                box(*rect).intersection(box(*crop)).area <= 0):
            broken += 1
            continue
        if target is not None:
            target = target.get_object()
        number = None
        if isinstance(target, str):
            dest = reader.named_destinations.get(target.lstrip("/"))
            if dest:
                number = reader.get_destination_page_number(dest)
        elif isinstance(target, list) and target:
            number = page_ids.get(getattr(target[0], "idnum", None))
        if number is None or not 0 <= number < len(reader.pages):
            broken += 1
        else:
            targets.add(number + 1)
    return sorted(targets), broken


def category(color, mode):
    if mode == "all":
        return "stroke"
    if isinstance(color, (tuple, list)) and len(color) == 3:
        r, g, b = color
        if g >= 0.3 and g > 1.4 * max(r, b):
            return "green"
        if r >= 0.35 and r > 1.4 * max(g, b):
            return "red"


def screen(page, scale, region, args):
    # 文字来自可检索层。按内容顺序分词，保留重叠的独立标注。
    x0, y0 = page.bbox[:2]

    def xy(point):
        return ((point[0] - x0) * scale, (point[1] - y0) * scale)

    words, bounds, seen = [], [], set()
    repeated = 0
    for word in page.extract_words(use_text_flow=True, x_tolerance=1, y_tolerance=1):
        rect = box(*xy((word["x0"], word["top"])), *xy((word["x1"], word["bottom"])))
        if rect.area and region.intersects(rect):
            # KiCad 的检索层可能在同一位置重复记录完全相同的文字。
            key = word["text"], rect.bounds
            if key in seen:
                repeated += 1
                continue
            seen.add(key)
            bounds.append(rect)
            words.append(word["text"])

    strokes, kinds = [], []
    skipped_curves = 0
    for drawing in page.lines + page.rects + page.curves:
        kind = category(drawing.get("stroking_color"), args.strokes)
        if not kind or not drawing.get("stroke"):
            continue
        start = None
        for op, *points in drawing.get("path", []):
            if op == "m":
                start = last = xy(points[0])
                continue
            if start is None:
                continue
            if op in ("l", "h"):
                end = xy(points[0]) if op == "l" else start
                line = LineString([last, end])
                if line.length >= args.min_line_mm and region.intersects(line):
                    strokes.append(line)
                    kinds.append(kind)
                last = end
            elif points:
                skipped_curves += 1
                last = xy(points[-1])

    labels, paths = STRtree(bounds), STRtree(strokes)
    hits = []
    for i, rect in enumerate(bounds):
        for j in labels.query(rect):
            if j > i and (rect & bounds[j] & region).area > 0.25 * min(rect.area, bounds[j].area):
                hits.append({"kind": "text_overlap", "words": [i, int(j)]})
        # 略过擦边，按文字内部的实际穿越长度判定，斜线也适用。
        inner = rect.buffer(-0.08) & region
        reasons = {kinds[j] for j in paths.query(inner) if inner.intersection(strokes[j]).length >= 0.35}
        for kind in sorted(reasons):
            hits.append({"kind": kind + "_through_text", "words": [i]})
    for hit in hits:
        ids = hit.pop("words")
        hit["boxes_mm"] = [[round(x, 3) for x in bounds[i].bounds] for i in ids]
        if args.include_text:
            hit["text"] = [words[i] for i in ids]
    return {"words": len(words), "repeated_words": repeated, "strokes": dict(Counter(kinds)),
            "skipped_curves": skipped_curves, "candidates": hits}


def inspect(args):
    report = {"pages": [], "missing_links": [], "incomplete": []}
    with args.pdf.open("rb") as stream, pdfplumber.open(args.pdf) as pdf:
        report["source_sha256"] = hashlib.sha256(stream.read()).hexdigest()
        stream.seek(0)
        reader = PdfReader(stream)
        if not pdf.pages or len(reader.pages) != len(pdf.pages):
            raise ValueError("Unable to establish page count")
        ids = {p.indirect_reference.idnum: i for i, p in enumerate(reader.pages)}
        for n, (page, raw) in enumerate(zip(pdf.pages, reader.pages), 1):
            scale = 25.4 * raw.user_unit / 72
            size = (float(page.width) * scale, float(page.height) * scale)
            area = box(0, 0, *size)
            region = box(*args.region_mm) if args.region_mm else area
            if not area.buffer(0.2).covers(region):
                report["incomplete"].append([n, "region_outside_page"])
            result = screen(page, scale, region, args)
            targets, broken = destinations(reader, raw, ids)
            result.update(page=n, size_mm=[round(v, 2) for v in size],
                          destinations=targets, broken_links=broken)
            if args.size_mm and any(abs(a - b) > 0.2 for a, b in zip(size, args.size_mm)):
                result["candidates"].append({"kind": "sheet_size"})
            if args.last_title and n == len(pdf.pages):
                words = "".join(page.extract_text(use_text_flow=True).casefold().split())
                if "".join(args.last_title.casefold().split()) not in words:
                    result["candidates"].append({"kind": "missing_last_title"})
            if not result["words"]:
                report["incomplete"].append([n, "no_searchable_words"])
            if not result["strokes"]:
                report["incomplete"].append([n, "no_matching_strokes"])
            report["pages"].append(result)
            page.close()
    if args.overview:
        for page in report["pages"][1:]:
            n = page["page"]
            if n not in report["pages"][0]["destinations"]:
                report["missing_links"].append([1, n])
            if 1 not in page["destinations"]:
                report["missing_links"].append([n, 1])
    report["candidate_count"] = sum(len(p["candidates"]) for p in report["pages"])
    report["broken_links"] = sum(p["broken_links"] for p in report["pages"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--overview", action="store_true", help="Check direct links both ways with page 1")
    parser.add_argument("--last-title", help="Search for this heading on the final page")
    parser.add_argument("--size-mm", nargs=2, type=float, metavar=("WIDTH", "HEIGHT"))
    parser.add_argument("--region-mm", nargs=4, type=float, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    parser.add_argument("--strokes", choices=("color", "all"), default="color")
    parser.add_argument("--min-line-mm", type=float, default=1.2)
    parser.add_argument("--include-text", action="store_true", help="Include potentially private label text")
    args = parser.parse_args()
    region = args.region_mm
    if region and (not all(map(math.isfinite, region)) or region[0] >= region[2] or region[1] >= region[3]):
        parser.error("Expected a nonempty region from top left to bottom right")
    if any(not math.isfinite(v) or v <= 0 for v in [args.min_line_mm, *(args.size_mm or [])]):
        parser.error("Expected positive dimensions")
    try:
        result = inspect(args)
    except (OSError, ValueError, PDFSyntaxError, PdfReadError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    if result["incomplete"]:
        return 2
    return int(bool(result["candidate_count"] or result["missing_links"] or result["broken_links"]))


if __name__ == "__main__":
    raise SystemExit(main())

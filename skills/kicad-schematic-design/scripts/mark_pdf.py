"""Draw review candidates and confirmed revision deltas on independent PDF copies."""

import argparse
from collections import defaultdict
from io import BytesIO
import json
import math
from pathlib import Path
import re

from PIL import ImageDraw, ImageFilter
import pikepdf as pk
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas
from shapely import Polygon, box, union_all

from pdf_common import digest, open_pdf, render, save_checked

PT = 72 / 25.4
SCALE = 3
PX = PT * SCALE


def rectangle(coords):
    if len(coords) != 4 or not all(map(math.isfinite, coords)):
        raise ValueError("Expected four finite coordinates")
    x, y, u, v = coords
    if u < x or v < y:
        raise ValueError("Reversed coordinates")
    return x, y, u, v


def read_index(path, sha):
    index = json.loads(path.read_text(encoding="utf-8-sig"))
    if index.get("source_sha256") != sha:
        raise ValueError("Index must match the unmarked PDF")
    return index


def changes(index, baseline):
    if index.get("baseline_sha256") != digest(baseline):
        raise ValueError("Baseline does not match the confirmed change index")
    if index.get("source_sha256") == index["baseline_sha256"]:
        raise ValueError("Identical baseline and candidate")
    with open_pdf(baseline):
        pass
    rows, messages = defaultdict(list), {}
    for change in index["changes"]:
        code = change["id"]
        if change.get("confirmed") is not True:
            raise ValueError(f"Unconfirmed change {code}")
        if not re.fullmatch(r"[0-9]{1,4}[A-Z]{1,3}", code) or not change["message"].strip():
            raise ValueError("A confirmed change requires an ID like 02A and a message")
        if messages.setdefault(code, change["message"]) != change["message"]:
            raise ValueError(f"Conflicting messages for {code}")
        shape = (Polygon(change["polygon_mm"]) if "polygon_mm" in change
                 else box(*rectangle(change["box_mm"])))
        if not shape.is_valid or not shape.area or shape.has_z:
            raise ValueError("Invalid change polygon")
        rows[change["page"]].append((f"D-{code}", shape, change.get("badge_mm")))
    if not rows:
        raise ValueError("Empty change index")
    return rows


def candidates(reports):
    rows = defaultdict(list)
    gaps = []
    for report in reports:
        gaps.extend(report["incomplete"])
        for page in report["pages"]:
            n = page["page"]
            gaps.extend(page.get("incomplete", []))
            for hit in page["candidates"]:
                if not hit.get("boxes_mm"):
                    gaps.append({"page": n, "kind": hit["kind"]})
                    continue
                # 引脚折返可能只有一维，先向外留白，再合并同处的筛查框。
                for coords in hit["boxes_mm"]:
                    x, y, u, v = rectangle(coords)
                    rows[n].append(box(x - 1.5, y - 1.5, u + 1.5, v + 1.5))
        if report.get("missing_links") or report.get("broken_links"):
            gaps.append({"kind": "review_navigation_separately"})
    frames = {}
    for n, boxes in rows.items():
        merged = union_all(boxes)
        parts = [merged] if merged.geom_type == "Polygon" else list(merged.geoms)
        parts.sort(key=lambda p: (p.bounds[1], p.bounds[0]))
        frames[n] = [(f"R-{n:02}-{i:02}", p.envelope, None) for i, p in enumerate(parts, 1)]
    return frames, gaps


def place_badge(image, region, label, requested):
    width, height = image.width / PX, image.height / PX
    x, y, u, v = region.bounds
    w, h = 3 + 2.1 * len(label), 5
    positions = []
    if requested is not None:
        positions.append(rectangle(requested))
    else:
        for gap in (0.7, 3, 6, 10):
            for a, b in ((x, y - h - gap), (u - w, y - h - gap), (u + gap, y),
                         (x - w - gap, y), (x, v + gap), (u - w, v + gap)):
                positions.append((a, b, a + w, b + h))
    for a, b, c, d in positions:
        if a < 0.5 or b < 0.5 or c > width - 0.5 or d > height - 0.5:
            continue
        if d - b < 4 or c - a < 1.9 * len(label) + 1:
            continue
        rect = tuple(round(k * PX) for k in (a, b, c, d))
        if image.crop(rect).getextrema()[0] > 200:
            return a, b, c, d
    return None


def visible_runs(polygon, mask, dashed):
    # 用实际渲染做遮挡掩模。跳过线框将压住文字、引脚或导线的部分。
    pts = list(polygon.exterior.coords)
    for p, q in zip(pts, pts[1:]):
        steps = max(1, math.ceil(math.dist(p, q) * PX))
        begin = None
        for i in range(steps + 1):
            x, y = (a + (b - a) * i / steps for a, b in zip(p, q))
            clear = mask.getpixel((round(x * PX), round(y * PX))) > 198
            if dashed and i % 24 >= 15:
                clear = False
            if clear and begin is None:
                begin = x, y
            if begin and (not clear or i == steps):
                if math.dist(begin, (x, y)) >= 0.45:
                    yield begin, (x, y)
                begin = None


def overlay(data, number, page, entries, review):
    if page.obj.get("/Rotate", 0) or page.obj.get("/UserUnit", 1) != 1:
        raise ValueError("Use unrotated, full-size PDF exports")
    media = tuple(map(float, page.mediabox))
    if media[:2] != (0, 0) or media != tuple(map(float, page.cropbox)):
        raise ValueError("Use an uncropped export with a zero origin")
    width, height = media[2:]
    area = box(0.5, 0.5, width / PT - 0.5, height / PT - 0.5)
    mask = render(data, number - 1, SCALE).convert("L").filter(ImageFilter.MinFilter(7))
    occupied = ImageDraw.Draw(mask)
    stream = BytesIO()
    pen = Canvas(stream, pagesize=(width, height))
    red = (0.82, 0.045, 0.09)
    pen.setStrokeColorRGB(*red)
    pen.setLineWidth(1.2 if review else 1.55)
    labels, skipped = [], []
    for label, polygon, requested in entries:
        if review:
            polygon = polygon & area
        if polygon.is_empty or not polygon.area or not area.covers(polygon):
            raise ValueError(f"Off-page frame {label}")
        badge = place_badge(mask, polygon, label, requested)
        runs = list(visible_runs(polygon, mask, review))
        if not badge or not runs:
            if not review:
                raise ValueError(f"No unobstructed frame or label for {label}")
            skipped.append({"page": number, "id": label, "box_mm": polygon.bounds})
            continue
        for start, end in runs:
            pen.line(start[0] * PT, height - start[1] * PT, end[0] * PT, height - end[1] * PT)
            occupied.line([tuple(round(z * PX) for z in p) for p in (start, end)], fill=0, width=6)
        x, y, u, v = badge
        occupied.rectangle([round(z * PX) for z in badge], fill=0)
        pen.setFillColorRGB(*red)
        pen.rect(x * PT, height - v * PT, (u - x) * PT, (v - y) * PT, stroke=0, fill=1)
        pen.setFillColorRGB(1, 1, 1)
        size = min(9, (u - x - 1) * PT / pen.stringWidth(label, "Helvetica-Bold", 1))
        pen.setFont("Helvetica-Bold", size)
        pen.drawCentredString((x + u) * PT / 2, height - (y + v) * PT / 2 - size * 0.34, label)
        labels.append(label)
    if labels:
        pen.showPage()
        pen.save()
        with pk.open(stream) as stamp:
            page.add_overlay(stamp.pages[0])
    return labels, skipped


def build(data, frames, review):
    labels, skipped = {}, []
    with open_pdf(data) as pdf:
        for n, entries in frames.items():
            if type(n) is not int or not 1 <= n <= len(pdf.pages):
                raise ValueError("Page outside document")
            codes, failed = overlay(data, n, pdf.pages[n - 1], entries, review)
            skipped.extend(failed)
            if codes:
                labels[n] = codes
        if not labels:
            return None, labels, skipped
        pdf.docinfo["/DrawingMarkup"] = "REVIEW" if review else "DIFF"
        out = save_checked(pdf, data)
    old, new = PdfReader(BytesIO(data)), PdfReader(BytesIO(out))
    for n, page in enumerate(new.pages, 1):
        before, after = old.pages[n - 1].extract_text(), page.extract_text()
        if not after.startswith(before) or any(code not in after[len(before):] for code in labels.get(n, [])):
            raise ValueError(f"Verify original text or badge on page {n}")
    return out, labels, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--review", nargs="+", type=Path, help="PDF or PDF-bound symbol reports")
    parser.add_argument("--baseline", type=Path, help="Previous normal PDF")
    parser.add_argument("--changes", type=Path, help="Confirmed delta index")
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    if bool(args.baseline) != bool(args.changes) or not (args.review or args.changes):
        parser.error("Use --review and/or both --baseline and --changes")
    folder = args.out_dir or args.pdf.parent
    if not folder.is_dir():
        parser.error("Select an existing output directory")
    try:
        source = args.pdf.read_bytes()
        sha = digest(source)
        jobs, gaps, outputs = {}, [], {}
        if args.changes:
            frames = changes(read_index(args.changes, sha), args.baseline.read_bytes())
            jobs[f"DIFF_vs_{args.baseline.stem}"] = frames
        if args.review:
            jobs["REVIEW"], gaps = candidates([read_index(p, sha) for p in args.review])
        for tag, frames in jobs.items():
            path = folder / f"{args.pdf.stem}_{tag}.pdf"
            if path.exists():
                raise ValueError("Choose a new output path")
            result, codes, failures = build(source, frames, tag == "REVIEW")
            gaps.extend(failures)
            if result:
                outputs[path] = result, codes
        for path, (result, _) in outputs.items():
            with path.open("xb") as stream:
                stream.write(result)
    except (OSError, ValueError, TypeError, KeyError, pk.PdfError) as exc:
        parser.error(str(exc))
    print(json.dumps(dict(source_sha256=sha, outputs={p.name: labels for p, (_, labels) in outputs.items()},
                          incomplete=gaps), indent=2))
    return 2 if gaps else int(not outputs)


if __name__ == "__main__":
    raise SystemExit(main())

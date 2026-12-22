"""Subset mapped TrueType programs in an unsigned KiCad PDF. Never modify the source."""

import argparse
from collections import Counter, defaultdict
from io import BytesIO
import json
from pathlib import Path
import struct

from fontTools import subset
from fontTools.ttLib import TTCollection, TTFont, TTLibError
import pikepdf as pk
from pypdf import PdfReader

from pdf_common import digest, open_pdf, render, save_checked


def name_key(name):
    return "".join(c for c in str(name).split("+")[-1].casefold() if c.isalnum())


def reduced(program, names, glyphs):
    if not names or "" in names:
        return None, "missing_font_name"
    if program.startswith(b"ttcf"):
        faces = TTCollection(BytesIO(program), lazy=True).fonts
    else:
        faces = [TTFont(BytesIO(program), lazy=True)]
    matches = [f for f in faces if names <= {name_key(f["name"].getDebugName(i) or "")
                                             for i in (1, 4, 6, 16)}]
    if len(matches) != 1:
        return None, "ambiguous_face"
    font = matches[0]
    # 尊重受限嵌入、禁止子集化及仅允许位图嵌入的标记。
    if "OS/2" not in font or font["OS/2"].fsType & 0x0302 or "glyf" not in font:
        return None, "restricted_or_unsupported"
    if not glyphs or max(glyphs) >= font["maxp"].numGlyphs:
        return None, "bad_mapping"
    options = subset.Options()
    options.retain_gids = True
    tool = subset.Subsetter(options=options)
    tool.populate(gids=glyphs)
    tool.subset(font)
    result = BytesIO()
    font.save(result)
    return result.getvalue(), None


def shrink(data):
    skipped = Counter()
    changed = 0
    with open_pdf(data) as doc:
        # 同一字体流可能由多页的不同 CID 映射共享，须先合并所有使用者。
        groups = defaultdict(list)
        supported = set()
        for obj in doc.objects:
            if not isinstance(obj, pk.Dictionary) or obj.get("/Type") != "/Font":
                continue
            if obj.get("/Subtype") == "/Type0" and obj.get("/Encoding") == "/Identity-H":
                supported.update(font.objgen for font in obj.get("/DescendantFonts", []))
            descriptor = obj.get("/FontDescriptor")
            if descriptor and "/FontFile2" in descriptor:
                groups[descriptor.FontFile2.objgen].append(obj)

        for consumers in groups.values():
            source = consumers[0].FontDescriptor.FontFile2
            glyphs, names = set(), set()
            for font in consumers:
                mapping = font.get("/CIDToGIDMap")
                if (font.objgen not in supported or font.get("/Subtype") != "/CIDFontType2"
                        or not isinstance(mapping, pk.Stream)):
                    skipped["unsupported_mapping"] += 1
                    break
                raw = mapping.read_bytes()
                if not raw or len(raw) % 2:
                    skipped["bad_mapping"] += 1
                    break
                glyphs.update(gid for gid, in struct.iter_unpack(">H", raw))
                names.add(name_key(font.FontDescriptor.FontName))
            else:
                program = source.read_bytes()
                replacement, reason = reduced(program, names, glyphs)
                if reason or len(replacement) >= len(program):
                    skipped[reason or "no_saving"] += 1
                    continue
                source.write(replacement)
                source.Length1 = len(replacement)
                changed += 1
        if not changed:
            return None, dict(changed=0, skipped=skipped or {"no_compatible_font": 1})
        out = save_checked(doc, data)

    if len(out) >= len(data):
        return None, dict(changed=0, skipped={"no_file_saving": 1})
    # 保留 GID 后仍须验证文字及真实渲染，防止检索正常而显示错误。
    original, saved = PdfReader(BytesIO(data)), PdfReader(BytesIO(out))
    for i, (a, b) in enumerate(zip(original.pages, saved.pages)):
        if a.extract_text() != b.extract_text():
            raise ValueError(f"Changed searchable text on page {i + 1}")
        if render(data, i).tobytes() != render(out, i).tobytes():
            raise ValueError(f"Changed rendering on page {i + 1}")
    return out, dict(changed=changed, skipped=skipped, pages_checked=len(saved.pages))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".pdf" or args.output.exists():
        parser.error("Select a new .pdf path")
    try:
        data = args.pdf.read_bytes()
        result, summary = shrink(data)
        if result is not None:
            with args.output.open("xb") as stream:
                stream.write(result)
    except (OSError, ValueError, TTLibError, pk.PdfError, KeyError) as exc:
        parser.error(str(exc))
    summary.update(source_sha256=digest(data), original_bytes=len(data),
                   output_bytes=len(result) if result else None)
    print(json.dumps(summary, indent=2))
    return 0 if result else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Shared validation for derived schematic PDFs."""

import hashlib
from io import BytesIO

import pikepdf as pk
import pypdfium2 as pdfium
from pypdf import PdfReader


def open_pdf(data):
    pdf = pk.open(BytesIO(data))
    if not len(pdf.pages) or "/DrawingMarkup" in pdf.docinfo:
        pdf.close()
        raise ValueError("Use a nonempty, unmarked PDF export")
    if pdf.is_encrypted or any(isinstance(obj, pk.Dictionary) and
                               (obj.get("/Type") == "/Sig" or "/ByteRange" in obj)
                               for obj in pdf.objects):
        pdf.close()
        raise ValueError("Encrypted or signed PDF. Use an unsigned export.")
    return pdf


def render(data, number, scale=2):
    """返回独立图像，不持有 PDFium 的底层缓冲区。"""
    with pdfium.PdfDocument(data) as doc:
        page = doc[number]
        bitmap = page.render(scale=scale, draw_annots=True)
        image = bitmap.to_pil().copy()
        bitmap.close()
        page.close()
        return image


def structure(data):
    reader = PdfReader(BytesIO(data))
    ids = {page.indirect_reference.idnum: i for i, page in enumerate(reader.pages)}

    def target(dest):
        if dest is None:
            return None
        obj = dest.get_object()
        if isinstance(obj, list) and obj:
            return (ids.get(getattr(obj[0], "idnum", None)), *map(str, obj[1:]))
        return str(obj)

    def bookmarks(nodes):
        return [bookmarks(n) if isinstance(n, list) else (n.title, reader.get_destination_page_number(n))
                for n in nodes]

    pages = []
    for page in reader.pages:
        links = []
        for ref in page.annotations or []:
            item = ref.get_object()
            if item.get("/Subtype") != "/Link":
                continue
            action = item["/A"] if "/A" in item else {}
            links.append((tuple(item.get("/Rect", [])), str(action.get("/S")),
                          target(item.get("/Dest", action.get("/D"))), str(action.get("/URI"))))
        pages.append((tuple(page.mediabox), tuple(page.cropbox), page.rotation, page.user_unit, links))
    names = {k: reader.get_destination_page_number(v) for k, v in reader.named_destinations.items()}
    return pages, names, bookmarks(reader.outline)


def save_checked(pdf, original):
    stream = BytesIO()
    pdf.save(stream, compress_streams=True)
    data = stream.getvalue()
    if structure(original) != structure(data):
        raise ValueError("Changed page geometry, links or bookmarks")
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()

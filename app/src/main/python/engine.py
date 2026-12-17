import json, sys, zipfile
from html import escape
from unittest.mock import MagicMock
for n in ("pikepdf", "pypdfium2", "pypdfium2.raw"):  # Android renders PDFs itself
    sys.modules[n] = MagicMock()
import cv2
import numpy as np
from PIL import Image
from ketab_ocr.book.convert import load_models
from ketab_ocr.book.layout.analyze import analyze_page

models = None


def clean(a):
    a = cv2.divide(a, cv2.GaussianBlur(a, (0, 0), 25), scale=255)
    small = 255 - cv2.resize(a, None, fx=.25, fy=.25)
    rot = lambda im, d, bg: cv2.warpAffine(im, cv2.getRotationMatrix2D((im.shape[1] / 2, im.shape[0] / 2), d, 1),
                                           im.shape[::-1], borderValue=bg)
    d = max(np.arange(-3, 3.1, .25), key=lambda d: rot(small, d, 0).sum(axis=1, dtype=float).var())
    return rot(a, d, 255)


def split(a, mode, b, ltr):
    """Crop rectangles (x0, y0, x1, y1) in reading order."""
    H, W = a.shape
    if mode == 0:
        return [(0, 0, W, H)]
    x0, x1, y0, y1 = int(b["l"] * W), int(b["r"] * W), int(b["t"] * H), int(b["b"] * H)
    ink = a[y0:y1, x0:x1] < 160
    w = x1 - x0
    g = int(b["m"] * W) - x0
    if mode == 1:
        cols = ink.mean(0)
        lo, hi = int(w * .35), int(w * .65)
        empty = cols[lo:hi] <= max(.01, cols.mean() * .15)
        best = run = end = 0
        for i, e in enumerate(empty):
            run = run + 1 if e else 0
            if run > best:
                best, end = run, i
        if best < 8:
            return [(x0, y0, x1, y1)]
        g = lo + end - best // 2
    rows = np.r_[False, ink.sum(1) > w * .004, False]
    edges = np.flatnonzero(rows[1:] != rows[:-1])
    bands = []
    for s, e in zip(edges[::2], edges[1::2]):
        full = bool(ink[s:e, max(g - 5, 0):g + 6].any())  # crosses the gutter
        if bands and bands[-1][2] == full:
            bands[-1][1] = e
        else:
            bands.append([s, e, full])
    out = []
    for s, e, full in bands:
        top, bot = y0 + max(int(s) - 6, 0), min(y0 + int(e) + 6, y1)
        if full:
            out.append((x0, top, x1, bot))
        else:
            c = [(x0 + g, top, x1, bot), (x0, top, x0 + g, bot)]
            out += c[::-1] if ltr else c
    return out


def process(path, models_dir, opts):
    global models
    models = models or load_models(model_dir=models_dir)
    o = json.loads(opts)
    a = np.array(Image.open(path).convert("L"))
    if o["enhance"]:
        a = clean(a)
    H, W = a.shape
    paras, marks = [], []
    for k, (x0, y0, x1, y1) in enumerate(split(a, o["mode"], o["box"], o["ltr"])):
        page = analyze_page(models, f"p{k}", Image.fromarray(a[y0:y1, x0:x1]).convert("RGB")).page
        new = True
        for ln in page.in_order():
            if new or ln.start:
                paras.append(ln.text)
            else:
                paras[-1] += " " + ln.text
            new = False
            l, t, r, b = ln.box
            marks.append([round((x0 + l) / W, 4), round((y0 + t) / H, 4), round((x0 + r) / W, 4), round((y0 + b) / H, 4)])
    text = "\n\n".join(paras).translate(str.maketrans("يك", "یک"))
    return json.dumps({"text": text, "marks": marks}, ensure_ascii=False)


def docx(text, path):
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(
        f'<w:p><w:pPr><w:bidi/></w:pPr><w:r><w:rPr><w:rtl/></w:rPr><w:t xml:space="preserve">{escape(l)}</w:t></w:r></w:p>'
        if any("\u0600" <= c <= "\u06ff" for c in l) else f'<w:p><w:r><w:t xml:space="preserve">{escape(l)}</w:t></w:r></w:p>'
        for l in text.split("\n") if l.strip() and not l.startswith("--- Page"))
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="{rel}" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<w:document xmlns:w="{w}"><w:body>{body}</w:body></w:document>')

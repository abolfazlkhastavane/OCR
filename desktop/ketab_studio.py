"""Ketab Studio: PySide6 GUI for ketab-ocr with column/margin handling."""
import html, json, os, sys, tempfile, time
if sys.stdout is None: sys.stdout = open(os.devnull, "w")
if sys.stderr is None: sys.stderr = open(os.devnull, "w")
from pathlib import Path
import numpy as np
import pymupdf
from PySide6.QtCore import QSettings, QSize, Qt, QThread, Signal, QRectF, QPointF
from PySide6.QtGui import QIcon, QKeySequence, QImage, QPixmap, QPainter, QPen, QColor
from PySide6.QtWidgets import *

DPI, CHUNK = 220, 4
DEFAULT = dict(l=.06, r=.94, t=.06, b=.94, m=.50)


FA = str.maketrans("يك", "یک")


def reflow(lines):
    """Join printed lines (already in reading order) into paragraphs."""
    out = []
    for ln in lines:
        if out and not ln.start:
            out[-1] += " " + ln.text
        else:
            out.append(ln.text)
    return "\n\n".join(out)


def clean(pix):
    """Flatten uneven paper, then straighten a slightly tilted scan. Returns PNG bytes."""
    import cv2
    a = cv2.imdecode(np.frombuffer(pix.tobytes("png"), np.uint8), cv2.IMREAD_GRAYSCALE)
    a = cv2.divide(a, cv2.GaussianBlur(a, (0, 0), 25), scale=255)
    small = 255 - cv2.resize(a, None, fx=.25, fy=.25)
    h, w = small.shape
    rot = lambda img, d, bg: cv2.warpAffine(img, cv2.getRotationMatrix2D((img.shape[1] / 2, img.shape[0] / 2), d, 1),
                                            img.shape[::-1], borderValue=bg)
    best = max(np.arange(-3, 3.1, .25), key=lambda d: rot(small, d, 0).sum(axis=1, dtype=float).var())
    return cv2.imencode(".png", rot(a, best, 255))[1].tobytes()


def find_gutter(page, clip):
    """Emptiest vertical band near the middle of clip -> x as 0..1 of clip, or None."""
    p = page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY, clip=clip)
    a = np.frombuffer(p.samples, np.uint8).reshape(p.height, p.stride)[:, :p.width]
    ink = (a < 160).mean(axis=0)
    lo, hi = int(p.width * .35), int(p.width * .65)
    empty = ink[lo:hi] <= max(.01, ink.mean() * .15)
    best = run = end = 0
    for i, e in enumerate(empty):
        run = run + 1 if e else 0
        if run > best:
            best, end = run, i
    return (lo + end - best / 2) / p.width if best >= 5 else None


def bands(page, box, mid):
    """Split box into (rect, is_full_width) bands: rows whose text crosses the gutter are full width."""
    p = page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY, clip=box)
    ink = np.frombuffer(p.samples, np.uint8).reshape(p.height, p.stride)[:, :p.width] < 160
    g = int((mid - box.x0) / box.width * p.width)
    rows = np.r_[False, ink.sum(axis=1) > max(1, p.width * .004), False]
    edges = np.flatnonzero(rows[1:] != rows[:-1])
    out = []
    for a, b in zip(edges[::2], edges[1::2]):
        full = bool(ink[a:b, max(g - 2, 0):g + 3].any())
        if out and out[-1][2] == full:
            out[-1][1] = b
        else:
            out.append([a, b, full])
    k = box.height / p.height
    return [(pymupdf.Rect(box.x0, box.y0 + max(a - 2, 0) * k, box.x1, box.y0 + min(b + 2, p.height) * k), f)
            for a, b, f in out]


class PageView(QWidget):
    """One page with 5 draggable lines, stored as fractions of the page."""
    def __init__(self):
        super().__init__()
        self.marks, self.pix, self.box, self.drag, self.title = [], None, dict(DEFAULT), None, ""
        self.setMouseTracking(True)
        self.setMinimumSize(280, 400)

    def area(self):
        s = self.pix.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - s.width()) / 2, 0, s.width(), s.height())

    def paintEvent(self, _):
        if not self.pix:
            q = QPainter(self)
            q.setPen(QPen(QColor("#7c6cff"), 2, Qt.DashLine))
            q.drawRoundedRect(self.rect().adjusted(8, 8, -8, -8), 18, 18)
            q.drawText(self.rect(), Qt.AlignCenter, "⬇\n\nDrop a PDF or image here")
            return
        q, a, b = QPainter(self), self.area(), self.box
        q.drawPixmap(a.toRect(), self.pix)
        X = lambda v: a.x() + v * a.width()
        Y = lambda v: a.y() + v * a.height()
        keep = QRectF(QPointF(X(b['l']), Y(b['t'])), QPointF(X(b['r']), Y(b['b'])))
        shade = QColor(0, 0, 0, 90)
        for r in (QRectF(a.left(), a.top(), a.width(), keep.top() - a.top()),
                  QRectF(a.left(), keep.bottom(), a.width(), a.bottom() - keep.bottom()),
                  QRectF(a.left(), keep.top(), keep.left() - a.left(), keep.height()),
                  QRectF(keep.right(), keep.top(), a.right() - keep.right(), keep.height())):
            q.fillRect(r, shade)
        for n, (x0, y0, x1, y1) in enumerate(self.marks, 1):
            r = QRectF(QPointF(X(x0), Y(y0)), QPointF(X(x1), Y(y1)))
            q.fillRect(r, QColor(255, 196, 0, 45))
            q.setPen(QColor("#0057d8"))
            q.drawText(QPointF(r.right() + 2, r.bottom()), str(n))
        q.setPen(QPen(QColor("#00a884"), 2))
        q.drawRect(keep)
        q.setPen(QPen(QColor("#e5484d"), 2, Qt.DashLine))
        q.drawLine(QPointF(X(b['m']), keep.top()), QPointF(X(b['m']), keep.bottom()))
        q.drawText(a.adjusted(6, 4, 0, 0), self.title)

    def mousePressEvent(self, e):
        if not self.pix:
            return
        a, p = self.area(), e.position()
        dist = {k: abs(p.x() - a.x() - self.box[k] * a.width()) for k in 'lrm'}
        dist |= {k: abs(p.y() - a.y() - self.box[k] * a.height()) for k in 'tb'}
        k = min(dist, key=dist.get)
        self.drag = k if dist[k] < 12 else None

    def mouseMoveEvent(self, e):
        if not (self.drag and self.pix):
            return
        a, p, k, b = self.area(), e.position(), self.drag, self.box
        v = (p.y() - a.y()) / a.height() if k in 'tb' else (p.x() - a.x()) / a.width()
        lo, hi = {'l': (0, b['m']), 'm': (b['l'], b['r']), 'r': (b['m'], 1),
                  't': (0, b['b']), 'b': (b['t'], 1)}[k]
        b[k] = min(max(v, lo + .01 if lo else 0), hi - .01 if hi < 1 else 1)
        self.update()

    def mouseReleaseEvent(self, _):
        self.drag = None


class Worker(QThread):
    text, progress, failed, marks = Signal(int, str), Signal(int), Signal(str), Signal(int, list)

    def __init__(self, path, pages, mode, boxes, ltr, enhance):
        super().__init__()
        self.enhance = enhance
        self.args = path, pages, mode, boxes, ltr

    def clips(self, page, i, mode, boxes, ltr):
        if mode == 0:
            return [page.rect]
        b, W, H = boxes[i % 2], page.rect.width, page.rect.height
        x0, x1, y0, y1 = b['l'] * W, b['r'] * W, b['t'] * H, b['b'] * H
        mid = b['m'] * W
        if mode == 1:
            g = find_gutter(page, pymupdf.Rect(x0, y0, x1, y1))
            if g is None:
                return [pymupdf.Rect(x0, y0, x1, y1)]
            mid = x0 + g * (x1 - x0)
        out = []
        for r, full in bands(page, pymupdf.Rect(x0, y0, x1, y1), mid):
            if full:
                out.append(r)
                continue
            cols = [pymupdf.Rect(mid, r.y0, x1, r.y1), pymupdf.Rect(x0, r.y0, mid, r.y1)]
            out += cols[::-1] if ltr else cols
        return out

    def run(self):
        path, pages, mode, boxes, ltr = self.args
        try:
            from ketab_ocr.book import convert
            extra = {}
            bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "models"
            if bundled.is_dir():  # offline build: use the models shipped with the app
                from ketab_ocr.book.convert import load_models
                extra["models"] = load_models(model_dir=bundled)
            with pymupdf.open(path) as src, tempfile.TemporaryDirectory() as tmp:
                for n in range(0, len(pages), CHUNK):
                    if self.isInterruptionRequested():
                        return
                    part, owner = pymupdf.open(), []
                    for i in pages[n:n + CHUNK]:
                        for clip in self.clips(src[i], i, mode, boxes, ltr):
                            pix = src[i].get_pixmap(dpi=DPI, clip=clip)
                            new = part.new_page(width=pix.width * 72 / DPI, height=pix.height * 72 / DPI)
                            new.insert_image(new.rect, stream=clean(pix) if self.enhance else pix.tobytes("png"))
                            owner.append((i, clip, src[i].rect))
                    pdf = Path(tmp) / f"part{n}.pdf"
                    part.save(pdf)
                    part.close()
                    result = convert(str(pdf), str(Path(tmp) / f"out{n}"), title="book", **extra)
                    found, where = {}, {}
                    for (i, c, full), pg in zip(owner, result.pages):
                        lines = pg.in_order()
                        found.setdefault(i, []).append(reflow(lines))
                        for ln in lines:
                            x0, y0, x1, y1 = ln.box
                            fx = lambda x: (c.x0 + x / pg.width * c.width) / full.width
                            fy = lambda y: (c.y0 + y / pg.height * c.height) / full.height
                            where.setdefault(i, []).append((fx(x0), fy(y0), fx(x1), fy(y1)))
                    for i in pages[n:n + CHUNK]:
                        self.marks.emit(i, where.get(i, []))
                        self.text.emit(i, "\n\n".join(found.get(i, [])))
                    self.progress.emit(min(n + CHUNK, len(pages)))
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


def theme(dark):
    bg, card, field, line, fg = (("#0d1017", "#151a23", "#1d2430", "#2a3342", "#e8ecf3") if dark
                                 else ("#f3f5f9", "#ffffff", "#ffffff", "#d8dee9", "#1c2433"))
    return f"""
QWidget {{ background:{bg}; color:{fg}; font-size:13px; }}
QLabel#brand {{ font-size:22px; font-weight:800; color:#7c6cff; }}
QLabel#stats {{ background:{card}; border:1px solid {line}; border-radius:14px; padding:6px 14px; }}
QPushButton, QComboBox, QSpinBox, QLineEdit {{ background:{field}; border:1px solid {line}; border-radius:9px; padding:7px 12px; }}
QPushButton:hover, QLineEdit:focus {{ border-color:#7c6cff; }}
QPushButton#go {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #7c6cff,stop:1 #00c2a8); color:white; border:0; font-weight:bold; padding:9px 24px; }}
QPushButton#go:disabled {{ background:{line}; }}
QPlainTextEdit, QListWidget {{ background:{card}; border:1px solid {line}; border-radius:12px; padding:6px; }}
QListWidget::item {{ border-radius:8px; padding:4px; }}
QListWidget::item:selected {{ background:#7c6cff; color:white; }}
QProgressBar {{ border:0; background:{field}; border-radius:6px; text-align:center; max-height:12px; }}
QProgressBar::chunk {{ border-radius:6px; background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #7c6cff,stop:1 #00c2a8); }}
"""


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Ketab Studio")
        self.resize(1450, 860)
        self.setAcceptDrops(True)
        self.doc = self.path = self.worker = None
        self.results, self.views = {}, [PageView(), PageView()]
        self.boxes = [dict(DEFAULT), dict(DEFAULT)]
        self.cfg = QSettings("KetabStudio", "KetabStudio")

        root, outer = QWidget(), QVBoxLayout()
        root.setLayout(outer)
        self.setCentralWidget(root)
        top = QHBoxLayout()
        outer.addLayout(top)

        def button(text, fn, keys=None, layout=top):
            b = QPushButton(text)
            b.clicked.connect(lambda: fn())
            if keys:
                b.setShortcut(QKeySequence(keys))
                b.setToolTip(keys)
            layout.addWidget(b)
            return b

        brand = QLabel("◆ Ketab Studio")
        brand.setObjectName("brand")
        top.addWidget(brand)
        button("Open", self.open, "Ctrl+O")
        self.mode = QComboBox()
        self.mode.addItems(["Engine auto layout", "Two columns: auto gutter", "Two columns: manual"])
        self.mode.setCurrentIndex(int(self.cfg.value("mode", 0)))
        self.ltr = QCheckBox("Left column first")
        self.first, self.last = QSpinBox(), QSpinBox()
        for w in (self.mode, self.ltr, QLabel("Pages"), self.first, QLabel("to"), self.last):
            top.addWidget(w)
        button("Auto margins", self.auto_margins)
        button("Reset lines", self.reset)
        top.addStretch()
        self.go = button("Start OCR", self.start, "Ctrl+Return")
        self.go.setObjectName("go")
        button("Cancel", lambda: self.worker and self.worker.requestInterruption(), "Esc")

        extra = QHBoxLayout()
        outer.addLayout(extra)
        self.stats = QLabel("No document")
        self.stats.setObjectName("stats")
        self.enhance = QCheckBox("Enhance scan (clean + deskew)")
        self.resume = QCheckBox("Skip finished pages")
        for w in (self.stats, self.enhance, self.resume):
            extra.addWidget(w)
        extra.addStretch()
        self.dark = True
        button("◐ Theme", self.toggle_theme, "Ctrl+T", extra)
        button("Replace all", self.replace_all, "Ctrl+H", extra)
        button("Export web page", self.export_html, None, extra)

        self.thumbs = QListWidget()
        self.thumbs.setIconSize(QSize(90, 120))
        self.thumbs.setFixedWidth(170)
        self.thumbs.currentRowChanged.connect(self.show_pages)
        pages = QWidget()
        row = QHBoxLayout(pages)
        for v in self.views:
            row.addWidget(v)
        panel = QWidget()
        col = QVBoxLayout(panel)
        tools = QHBoxLayout()
        col.addLayout(tools)
        self.find = QLineEdit(placeholderText="Find in text, then press Enter")
        self.find.returnPressed.connect(self.search)
        tools.addWidget(self.find)
        button("Copy all", lambda: QApplication.clipboard().setText(self.out.toPlainText()), layout=tools)
        button("Save", self.save, "Ctrl+S", tools)
        self.out = QPlainTextEdit()
        opt = self.out.document().defaultTextOption()
        opt.setTextDirection(Qt.LayoutDirectionAuto)
        self.out.document().setDefaultTextOption(opt)
        self.out.setStyleSheet("font-size:17px; font-family:Vazirmatn, Tahoma;")
        self.marks = {}
        self.show_marks = QCheckBox("Show reading order", checked=True)
        self.show_marks.toggled.connect(self.show_pages)
        top.addWidget(self.show_marks)
        button("A+", lambda: self.out.zoomIn(), "Ctrl+=", tools)
        button("A-", lambda: self.out.zoomOut(), "Ctrl+-", tools)
        button("Export Word", self.export_docx, "Ctrl+E", tools)
        col.addWidget(self.out)
        split = QSplitter()
        for w in (self.thumbs, pages, panel):
            split.addWidget(w)
        split.setSizes([170, 750, 520])
        outer.addWidget(split, 1)
        self.bar = QProgressBar()
        outer.addWidget(self.bar)
        self.statusBar().showMessage("Drop a PDF here or press Ctrl+O")

    def dragEnterEvent(self, e):
        if any(u.toLocalFile().lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")) for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.open(e.mimeData().urls()[0].toLocalFile())

    def pixmap(self, i, dpi):
        p = self.doc[i].get_pixmap(dpi=dpi, alpha=False)
        return QPixmap.fromImage(QImage(p.samples, p.width, p.height, p.stride, QImage.Format_RGB888).copy())

    def open(self, path=None):
        if self.worker and self.worker.isRunning():
            return
        path = path or QFileDialog.getOpenFileName(self, "Open", "", "PDF or image (*.pdf *.png *.jpg *.jpeg *.tif *.tiff)")[0]
        if not path:
            return
        try:
            doc = pymupdf.open(path)
            if doc.needs_pass:
                raise ValueError("This PDF is password protected")
        except Exception as e:
            QMessageBox.critical(self, "Cannot open", str(e))
            return
        self.doc, self.path, self.results, self.marks = doc, path, {}, {}
        self.out.clear()
        self.thumbs.clear()
        for s in (self.first, self.last):
            s.setRange(1, len(doc))
        self.first.setValue(1)
        self.last.setValue(len(doc))
        for i in range(len(doc)):
            self.thumbs.addItem(QListWidgetItem(f"{i + 1}"))
        for i in range(min(len(doc), 40)):
            self.thumbs.item(i).setIcon(QIcon(self.pixmap(i, 20)))
        self.reset()
        self.thumbs.setCurrentRow(0)
        try:
            data = json.loads(self.session().read_text(encoding="utf-8"))
            self.results = {int(k): v for k, v in data["text"].items()}
            self.marks = {int(k): v for k, v in data["marks"].items()}
        except (OSError, ValueError, KeyError):
            pass
        self.render()
        self.resume.setChecked(0 < len(self.results) < len(self.doc))
        self.setWindowTitle(f"Ketab Studio - {Path(path).name}")

    def show_pages(self, *_):
        n = self.thumbs.currentRow()
        if not self.doc or n < 0:
            return
        self.thumbs.item(n).setIcon(QIcon(self.pixmap(n, 20)))
        for k, v in enumerate(self.views):
            i = n + k
            v.pix = None
            if i < len(self.doc):
                v.pix, v.box, v.title = self.pixmap(i, 100), self.boxes[i % 2], f"Page {i + 1}"
            v.marks = self.marks.get(i, []) if self.show_marks.isChecked() else []
            v.update()
        self.find_page(n)

    def find_page(self, n):
        c = self.out.document().find(f"--- Page {n + 1} ---")
        if not c.isNull():
            self.out.setTextCursor(c)
            self.out.centerCursor()

    def reset(self):
        self.boxes = [dict(DEFAULT), dict(DEFAULT)]
        self.show_pages()

    def auto_margins(self):
        """Fit the green box to the ink found on up to 10 odd and 10 even pages."""
        if not self.doc:
            return
        for parity in (0, 1):
            found = []
            for i in range(self.first.value() - 1 + parity, self.last.value(), 2)[:10]:
                p = self.doc[i].get_pixmap(dpi=50, colorspace=pymupdf.csGRAY)
                ink = np.frombuffer(p.samples, np.uint8).reshape(p.height, p.stride)[:, :p.width] < 160
                xs, ys = np.flatnonzero(ink.mean(0) > .01), np.flatnonzero(ink.mean(1) > .01)
                if len(xs) and len(ys):
                    found.append((xs[0] / p.width, xs[-1] / p.width, ys[0] / p.height, ys[-1] / p.height))
            if found:
                a = np.array(found)
                side = (self.first.value() - 1 + parity) % 2
                l, r, t, b = a[:, 0].min(), a[:, 1].max(), a[:, 2].min(), a[:, 3].max()
                self.boxes[side].update(l=max(l - .01, 0), r=min(r + .01, 1), t=max(t - .01, 0),
                                        b=min(b + .01, 1), m=(l + r) / 2)
        self.show_pages()

    def start(self):
        if not self.doc or (self.worker and self.worker.isRunning()):
            return
        pages = list(range(self.first.value() - 1, self.last.value()))
        if self.resume.isChecked():
            pages = [i for i in pages if i not in self.results]
        if not pages:
            self.statusBar().showMessage("Those pages are done. Untick 'Skip finished pages' to redo them.")
            return
        self.cfg.setValue("mode", self.mode.currentIndex())
        for i in pages:
            self.results.pop(i, None)
            self.marks.pop(i, None)
        self.render()
        self.t0, self.total = time.time(), len(pages)
        self.bar.setRange(0, len(pages))
        self.bar.setValue(0)
        self.worker = Worker(self.path, pages, self.mode.currentIndex(),
                             [dict(b) for b in self.boxes], self.ltr.isChecked(), self.enhance.isChecked())
        self.worker.text.connect(self.add_text)
        self.worker.marks.connect(self.marks.__setitem__)
        self.worker.progress.connect(self.advance)
        self.worker.failed.connect(lambda m: QMessageBox.critical(self, "OCR failed", m))
        self.worker.finished.connect(self.done)
        self.go.setEnabled(False)
        self.statusBar().showMessage("Working... models are downloaded on the first run")
        self.worker.start()

    def add_text(self, i, text):
        text = text.translate(FA)
        self.results[i] = text
        self.render()
        self.thumbs.setCurrentRow(i)
        self.show_pages()

    def session(self):
        return Path(str(self.path) + ".ketab.json")

    def render(self):
        self.out.setPlainText("\n".join(f"--- Page {i + 1} ---\n{t}\n" for i, t in sorted(self.results.items())))
        words = sum(len(t.split()) for t in self.results.values())
        self.stats.setText(f"{len(self.results)}/{len(self.doc)} pages  •  {words:,} words")

    def keep(self):
        """Save OCR results beside the file so a long book can be resumed."""
        try:
            self.session().write_text(json.dumps({"text": self.results, "marks": self.marks}), encoding="utf-8")
        except OSError as e:
            self.statusBar().showMessage(f"Could not save session: {e}")

    def toggle_theme(self):
        self.dark = not self.dark
        QApplication.instance().setStyleSheet(theme(self.dark))

    def replace_all(self):
        old, ok = QInputDialog.getText(self, "Replace all", "Find:", text=self.find.text())
        if not (ok and old):
            return
        new, ok = QInputDialog.getText(self, "Replace all", "Replace with:")
        if ok:
            self.results = {i: t.replace(old, new) for i, t in self.results.items()}
            self.render()
            self.keep()

    def export_html(self):
        path = QFileDialog.getSaveFileName(self, "Export web page", Path(self.path or "book").stem + ".html", "HTML (*.html)")[0]
        if not path:
            return
        nav, body = [], []
        for line in self.out.toPlainText().split("\n"):
            if line.startswith("--- Page "):
                n = line.split()[2]
                nav.append(f'<a href="#p{n}">{n}</a>')
                body.append(f'<h4 id="p{n}">— {n} —</h4>')
            elif line.strip():
                body.append(f'<p dir="auto">{html.escape(line)}</p>')
        css = "body{max-width:44em;margin:auto;padding:1em;font:18px/2 Vazirmatn,Tahoma;color-scheme:light dark}nav a{margin:4px}h4{text-align:center;opacity:.5}"
        Path(path).write_text(f'<!doctype html><meta charset="utf-8"><style>{css}</style><nav>{" ".join(nav)}</nav>{"".join(body)}', encoding="utf-8")

    def advance(self, n):
        self.keep()
        self.bar.setValue(n)
        left = (time.time() - self.t0) / n * (self.total - n)
        self.statusBar().showMessage(f"{n}/{self.total} pages, about {int(left // 60)}m {int(left % 60)}s left")

    def done(self):
        self.go.setEnabled(True)
        self.resume.setChecked(0 < len(self.results) < len(self.doc))
        words = sum(len(t.split()) for t in self.results.values())
        self.statusBar().showMessage(f"Stopped or finished: {len(self.results)} pages, {words} words")

    def export_docx(self):
        from docx import Document
        from docx.oxml.ns import qn
        path = QFileDialog.getSaveFileName(self, "Export Word", Path(self.path or "book").stem + ".docx", "Word (*.docx)")[0]
        if not path:
            return
        d = Document()
        for line in self.out.toPlainText().split("\n"):
            if not line.strip() or line.startswith("--- Page"):
                continue
            p = d.add_paragraph()
            run = p.add_run(line)
            if any("\u0600" <= c <= "\u06ff" for c in line):
                p._p.get_or_add_pPr().append(p._p.makeelement(qn("w:bidi"), {}))
                run.font.rtl = True
        d.save(path)

    def search(self):
        if not self.out.find(self.find.text()):
            c = self.out.textCursor()
            c.movePosition(c.MoveOperation.Start)
            self.out.setTextCursor(c)
            self.out.find(self.find.text())

    def save(self):
        name = Path(self.path).stem if self.path else "book"
        path, _ = QFileDialog.getSaveFileName(self, "Save text", name + ".txt", "Text (*.txt);;Markdown (*.md)")
        if path:
            Path(path).write_text(self.out.toPlainText(), encoding="utf-8")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(theme(True))
    w = Main()
    w.show()
    if len(sys.argv) > 1:
        w.open(sys.argv[1])
    sys.exit(app.exec())

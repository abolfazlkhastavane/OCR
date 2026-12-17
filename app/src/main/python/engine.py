import sys
from unittest.mock import MagicMock

# PDF pages are rendered by Android, so the desktop PDF libraries are never called.
for name in ("pikepdf", "pypdfium2", "pypdfium2.raw"):
    sys.modules[name] = MagicMock()

from ketab_ocr.book.convert import convert, load_models

models = None


def ocr(images, out, models_dir, listener):
    global models
    models = models or load_models(model_dir=models_dir)
    result = convert([str(p) for p in images], out, title="book", models=models,
                     progress=lambda k, page: listener.onPage(k + 1))
    return "\n\n".join("\n".join(l.text for l in p.in_order()) for p in result.pages)

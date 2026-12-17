#!/usr/bin/env bash
# Put the engine source and models inside the project (needs internet once).
set -euo pipefail
cd "$(dirname "$0")"
pip install ketab-ocr==1.8.1
pip download --no-deps ketab-ocr==1.8.1 -d /tmp/kw
unzip -oq /tmp/kw/ketab_ocr-*.whl 'ketab_ocr/*' -d app/src/main/python
python - <<'PY'
from huggingface_hub import hf_hub_download
from ketab_ocr.book.convert import BOOK_MODELS, DEFAULT_VERSION, HUB_REPO
for name in [f"models/{DEFAULT_VERSION}.onnx", *BOOK_MODELS.values()]:
    hf_hub_download(HUB_REPO, name, local_dir="app/src/main/assets/models")
PY
rm -rf app/src/main/assets/models/.cache

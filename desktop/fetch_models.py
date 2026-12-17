from huggingface_hub import hf_hub_download
from ketab_ocr.book.convert import BOOK_MODELS, DEFAULT_VERSION, HUB_REPO

for name in [f"models/{DEFAULT_VERSION}.onnx", *BOOK_MODELS.values()]:
    hf_hub_download(HUB_REPO, name, local_dir="models")

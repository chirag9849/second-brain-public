"""Download the public model Second Brain needs into models/ (by hand only).

    python tools/fetch_models.py           show sizes, then download what is missing
    python tools/fetch_models.py --list    show sizes and status only

The model is the public fastembed one that secondbrain/meaning.py loads
(BAAI/bge-small-en-v1.5, quantized, from Qdrant/bge-small-en-v1.5-onnx-Q on Hugging Face),
into the same cache folder meaning.py reads. Files that already exist are skipped.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"
MODEL = "BAAI/bge-small-en-v1.5"
SOURCE = "https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q"
SIZE_MB = 67
CHECK_FILE = "model_optimized.onnx"
PERSONAL = ("This downloads only the public search model. It never reads or sends your notes, "
            "data, config or keys.")


def model_present(models_dir: Path) -> bool:
    snaps = Path(models_dir) / "models--Qdrant--bge-small-en-v1.5-onnx-Q" / "snapshots"
    return snaps.is_dir() and any((s / CHECK_FILE).exists() for s in snaps.iterdir())


def fastembed_download(models_dir: Path) -> None:
    """Same cache settings as secondbrain/meaning.py, so the app finds the files."""
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(models_dir / ".hf"))
    from fastembed import TextEmbedding
    TextEmbedding(MODEL, cache_dir=str(models_dir), threads=1, providers=["CPUExecutionProvider"])


def run(argv=None, models_dir=MODELS_DIR, downloader=fastembed_download, out=print) -> int:
    argv = sys.argv[1:] if argv is None else argv
    present = model_present(models_dir)
    out(f"{MODEL}  about {SIZE_MB} MB  {SOURCE}  -> {models_dir}  [{'present' if present else 'missing'}]")
    out(PERSONAL)
    if "--list" in argv:
        return 0
    if present:
        out("Nothing to download: the model is already there.")
        return 0
    try:
        downloader(models_dir)
    except Exception as exc:
        out(f"Download failed ({type(exc).__name__}): {exc}")
        return 1
    out("Downloaded the model." if model_present(models_dir) else "Download finished but the model files were not found.")
    return 0


if __name__ == "__main__":
    sys.exit(run())

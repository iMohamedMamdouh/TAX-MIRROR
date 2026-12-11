import json
import os
import shutil
import tempfile
from pathlib import Path

# Unit tests never download or load the 2 GB bge-m3 model.
os.environ.setdefault("EMBEDDING_BACKEND", "hashing")
os.environ.setdefault("EMBEDDING_PRELOAD", "false")


def _sample_rules_dir() -> Path:
    """Most pipeline tests are written around the SAMPLE-* fixtures (placeholder rules and brackets).
    They run on a copy of rules_data holding only those fixtures, with the real facts.json and templates,
    so the real rules drafted from the official texts do not change their scenarios. The real rules are
    tested directly against backend/rules_data (tests/test_real_rules.py)."""
    src = Path(__file__).resolve().parents[1] / "rules_data"
    dst = Path(tempfile.mkdtemp(prefix="tax-mirror-sample-rules-"))
    shutil.copy(src / "facts.json", dst / "facts.json")
    shutil.copytree(src / "templates", dst / "templates")
    (dst / "rules").mkdir()
    for f in (src / "rules").glob("SAMPLE-*.json"):
        shutil.copy(f, dst / "rules" / f.name)
    tables = json.loads((src / "simplified_brackets.json").read_text(encoding="utf-8"))
    samples = [t for t in tables if t["id"].startswith("SAMPLE-")]
    (dst / "simplified_brackets.json").write_text(json.dumps(samples, ensure_ascii=False), encoding="utf-8")
    return dst


if "RULES_DIR" not in os.environ:
    os.environ["RULES_DIR"] = str(_sample_rules_dir())
# SAMPLE-* rules and brackets are test fixtures: loaded in tests, off by default in the app.
os.environ.setdefault("LOAD_SAMPLE_RULES", "true")

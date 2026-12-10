"""Keep the production corpus volume in step with the corpus shipped in the image.

In production CORPUS_DIR points at a Docker volume, so documents uploaded through /admin/corpus or the
rule-update workflow survive rebuilds. The image still carries the repository's corpus (/app/corpus).
On every deploy this merges the two:

- a source only in the image → copied into the volume (file + manifest entry);
- a source in both → the higher `version` wins; on a tie the volume's entry is kept (it may hold a
  reviewed upload); a file the volume lacks is copied;
- a source only in the volume → kept (an upload made on the server);
- reviewed transcripts (transcripts/*.txt) the volume lacks are copied.

Nothing in the volume is deleted or overwritten by an older version. Then run ingest so new or changed
sources reach the search index (ingest skips unchanged content by hash).

    python -m app.knowledge.seed --from /app/corpus             # into CORPUS_DIR
"""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from app.knowledge.manifest import Manifest, load_manifest, save_manifest

log = logging.getLogger(__name__)


@dataclass
class SeedResult:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    files_copied: int = 0


def _copy(src_dir: Path, dst_dir: Path, rel: str | None, overwrite: bool) -> bool:
    if not rel:
        return False
    src, dst = src_dir / rel, dst_dir / rel
    if not src.is_file() or (dst.exists() and not overwrite):
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".seed")
    shutil.copy2(src, tmp)
    tmp.replace(dst)
    return True


def seed_corpus(src_dir: Path, dst_dir: Path) -> SeedResult:
    src_dir, dst_dir = Path(src_dir), Path(dst_dir)
    if src_dir.resolve() == dst_dir.resolve():
        return SeedResult()
    result = SeedResult()
    dst_dir.mkdir(parents=True, exist_ok=True)
    src_manifest = load_manifest(src_dir / "sources.json")
    dst_path = dst_dir / "sources.json"
    if dst_path.is_file():
        dst_manifest = load_manifest(dst_path)
    else:
        dst_manifest = Manifest(version=src_manifest.version, note=src_manifest.note, sources=[])

    for entry in src_manifest.sources:
        current = dst_manifest.get(entry.id)
        if current is None:
            dst_manifest.upsert(entry)
            result.added.append(entry.id)
            result.files_copied += _copy(src_dir, dst_dir, entry.file, overwrite=True)
        elif entry.version > current.version:
            dst_manifest.upsert(entry)
            result.updated.append(entry.id)
            result.files_copied += _copy(src_dir, dst_dir, entry.file, overwrite=True)
        else:
            result.kept.append(entry.id)
            if current.file == entry.file and current.sha256 == entry.sha256:
                result.files_copied += _copy(src_dir, dst_dir, entry.file, overwrite=False)

    transcripts = src_dir / "transcripts"
    if transcripts.is_dir():
        for t in sorted(transcripts.glob("*.txt")):
            result.files_copied += _copy(src_dir, dst_dir, f"transcripts/{t.name}", overwrite=False)

    save_manifest(dst_manifest, dst_path)
    return result


def main(argv: list[str] | None = None) -> int:
    from app.core.config import get_settings

    parser = argparse.ArgumentParser(description="Merge the image's corpus into CORPUS_DIR (production volume)")
    parser.add_argument("--from", dest="src", required=True, help="corpus shipped in the image, e.g. /app/corpus")
    args = parser.parse_args(argv)
    dst = get_settings().corpus_path
    r = seed_corpus(Path(args.src), dst)
    print(f"corpus seed → {dst}: added {len(r.added)}, updated {len(r.updated)}, kept {len(r.kept)}, "
          f"files copied {r.files_copied}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

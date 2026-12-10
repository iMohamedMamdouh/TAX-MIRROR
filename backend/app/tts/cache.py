"""Audio cache: the same answer text with the same voice is synthesized once.

Key = sha256 of the provider's cache id (provider, endpoint, model, voice, format, language) and the text.
Layer 1: in-memory LRU bounded by bytes (per worker). Layer 2 (optional, TTS_CACHE_DIR): files shared by
all workers, written atomically with 0600 permissions; oldest files are removed past the byte budget.
Only answer audio is cached (built from server text, never user input), and keys reveal no text.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict
from pathlib import Path

from app.tts.providers import Audio


def cache_key(provider_id: str, text: str) -> str:
    return hashlib.sha256(f"{provider_id}\n{text}".encode()).hexdigest()


class AudioCache:
    def __init__(self, max_bytes: int, directory: str | Path | None = None, disk_max_bytes: int | None = None):
        self.max_bytes = max(0, max_bytes)
        self.disk_max_bytes = disk_max_bytes if disk_max_bytes is not None else self.max_bytes * 8
        self.dir = Path(directory) if directory else None
        self._mem: OrderedDict[str, Audio] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()
        if self.dir:
            self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    # ---------------------------------------------------------- memory
    def _mem_get(self, key: str) -> Audio | None:
        with self._lock:
            a = self._mem.get(key)
            if a is not None:
                self._mem.move_to_end(key)
            return a

    def _mem_put(self, key: str, audio: Audio) -> None:
        if len(audio.data) > self.max_bytes:
            return
        with self._lock:
            if key in self._mem:
                return
            self._mem[key] = audio
            self._size += len(audio.data)
            while self._size > self.max_bytes and self._mem:
                _, old = self._mem.popitem(last=False)
                self._size -= len(old.data)

    # ---------------------------------------------------------- disk
    def _paths(self, key: str) -> tuple[Path, Path]:
        assert self.dir is not None
        return self.dir / f"{key}.audio", self.dir / f"{key}.json"

    def _disk_get(self, key: str) -> Audio | None:
        if not self.dir:
            return None
        data_p, meta_p = self._paths(key)
        try:
            mime = json.loads(meta_p.read_text())["mime"]
            data = data_p.read_bytes()
        except (OSError, ValueError, KeyError):
            return None
        os.utime(data_p)  # LRU by access time
        return Audio(data, mime)

    def _write(self, path: Path, data: bytes) -> None:
        tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        tmp.replace(path)

    def _disk_put(self, key: str, audio: Audio) -> None:
        if not self.dir:
            return
        data_p, meta_p = self._paths(key)
        try:
            self._write(meta_p, json.dumps({"mime": audio.mime}).encode())
            self._write(data_p, audio.data)
            self._prune()
        except OSError:
            pass  # a cache must never break an answer

    def _prune(self) -> None:
        files = sorted(self.dir.glob("*.audio"), key=lambda p: p.stat().st_mtime)  # type: ignore[union-attr]
        total = sum(p.stat().st_size for p in files)
        while files and total > self.disk_max_bytes:
            p = files.pop(0)
            total -= p.stat().st_size
            p.unlink(missing_ok=True)
            p.with_suffix(".json").unlink(missing_ok=True)

    # ---------------------------------------------------------- public
    def get(self, key: str) -> Audio | None:
        audio = self._mem_get(key)
        if audio is None:
            audio = self._disk_get(key)
            if audio is not None:
                self._mem_put(key, audio)
        return audio

    def put(self, key: str, audio: Audio) -> None:
        self._mem_put(key, audio)
        self._disk_put(key, audio)

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()
            self._size = 0

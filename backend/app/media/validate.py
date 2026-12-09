"""Upload validation: declared MIME type must be allowed AND match the file's magic bytes.

Image dimensions are read from the header before any decoding, so a decompression bomb is refused
without allocating its pixels.
"""

from __future__ import annotations

import struct

AUDIO_TYPES = {
    "audio/webm": "webm", "video/webm": "webm", "audio/ogg": "ogg", "application/ogg": "ogg",
    "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/m4a": "m4a",
    "audio/aac": "m4a", "video/mp4": "m4a",
}
DOCUMENT_TYPES = {"image/jpeg": "jpeg", "image/jpg": "jpeg", "image/png": "png", "image/webp": "webp",
                  "application/pdf": "pdf"}
SUFFIX = {"webm": ".webm", "ogg": ".ogg", "mp3": ".mp3", "m4a": ".m4a", "jpeg": ".jpg", "png": ".png",
          "webp": ".webp", "pdf": ".pdf"}


class UploadRejected(ValueError):
    def __init__(self, code: str, status: int = 415):
        super().__init__(code)
        self.code = code
        self.status = status


def sniff(data: bytes) -> str | None:
    """Return the real format from magic bytes, or None."""
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if data.startswith(b"OggS"):
        return "ogg"
    if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mp3"
    if data[4:8] == b"ftyp":
        return "m4a"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"%PDF-"):
        return "pdf"
    return None


def _base_type(content_type: str | None) -> str:
    return (content_type or "").split(";")[0].strip().lower()


def check_upload(data: bytes, content_type: str | None, allowed: dict[str, str], max_bytes: int) -> str:
    """→ the verified format. Raises UploadRejected."""
    if not data:
        raise UploadRejected("empty_file", 422)
    if len(data) > max_bytes:
        raise UploadRejected("file_too_large", 413)
    declared = allowed.get(_base_type(content_type))
    if declared is None:
        raise UploadRejected("unsupported_type")
    real = sniff(data)
    if real is None or real not in set(allowed.values()):
        raise UploadRejected("type_mismatch")
    # Containers are loosely labelled by browsers (audio/mp4 vs video/mp4, webm audio vs video); within one
    # family the bytes decide. Across families (e.g. a PDF labelled image/png) it is refused.
    if declared != real and not ({declared, real} <= set(AUDIO_TYPES.values())):
        raise UploadRejected("type_mismatch")
    return real


def image_size(data: bytes, fmt: str) -> tuple[int, int] | None:
    """(width, height) from the header, without decoding. None if it cannot be read."""
    try:
        if fmt == "png":
            w, h = struct.unpack(">II", data[16:24])
            return w, h
        if fmt == "jpeg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                length = struct.unpack(">H", data[i + 2:i + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                i += 2 + length
            return None
        if fmt == "webp":
            chunk = data[12:16]
            if chunk == b"VP8X":
                w = int.from_bytes(data[24:27], "little") + 1
                h = int.from_bytes(data[27:30], "little") + 1
                return w, h
            if chunk == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return w & 0x3FFF, h & 0x3FFF
            if chunk == b"VP8L":
                b = data[21:25]
                w = 1 + (((b[1] & 0x3F) << 8) | b[0])
                h = 1 + (((b[3] & 0x0F) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
                return w, h
    except (struct.error, IndexError):
        return None
    return None

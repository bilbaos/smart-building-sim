"""Kodowanie szeregow czasowych: JSON skompresowany gzipem.

Probki przebiegu maja kilkadziesiat pol liczbowych o powtarzalnych nazwach, wiec
gzip zmniejsza je kilkunastokrotnie. Ten sam format trzymaja w pamieci sesje gosci.
"""

from __future__ import annotations

import gzip
import json
from typing import Any

ENCODING = "gzip-json"


def encode_samples(samples: list[dict[str, Any]]) -> bytes:
    raw = json.dumps(samples, separators=(",", ":"), default=str).encode("utf-8")
    return gzip.compress(raw, compresslevel=6)


def decode_samples(data: bytes, encoding: str = ENCODING) -> list[dict[str, Any]]:
    if encoding != ENCODING:
        raise ValueError(f"Nieznane kodowanie szeregu czasowego: {encoding!r}")
    decoded: list[dict[str, Any]] = json.loads(gzip.decompress(data).decode("utf-8"))
    return decoded

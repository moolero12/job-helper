"""Bloqueo persistente de ejecuciones en un fichero local."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


class FileRunBlocker:
    """Mantiene el bloqueo hasta que la persona borra manualmente el fichero."""

    def __init__(self, path: str | Path = "data/run-block") -> None:
        self._path = Path(path)

    def blocked(self) -> bool:
        """Decide por la existencia del fichero, sin interpretar su contenido."""
        return os.path.lexists(self._path)

    def block(self, *, signal: str, when: datetime) -> None:
        """Escribe la señal y la fecha del bloqueo."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"signal": signal, "blocked_at": _iso_utc(when)}
        # Windows no expone O_NOFOLLOW; conserva la protección donde existe.
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(self._path, flags, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
            stream.write("\n")


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()

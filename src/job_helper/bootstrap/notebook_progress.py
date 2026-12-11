"""Barra de actividad y avance para celdas largas de Jupyter."""

from __future__ import annotations

from contextlib import contextmanager
from html import escape
from threading import Event, Lock, Thread
from time import monotonic
from typing import Iterator


class NotebookProgress:
    """Muestra contadores reales cuando existen y actividad cuando no existen."""

    def __init__(self, label: str) -> None:
        from IPython.display import display
        from ipywidgets import HTML, IntProgress, VBox

        self._label = escape(label)
        self._bar = IntProgress(value=10, min=0, max=100, description="Actividad")
        self._status = HTML(value=f"{self._label}: iniciando…")
        self._stop = Event()
        self._lock = Lock()
        self._stage: tuple[str, int, int] | None = None
        self._started = monotonic()
        self._thread = Thread(target=self._animate, daemon=True)
        display(VBox((self._bar, self._status)))
        self._thread.start()

    def update(self, stage: str, done: int, total: int) -> None:
        """Recibe un contador de trabajo real; nunca calcula tiempo restante."""
        with self._lock:
            self._stage = (escape(stage), max(done, 0), max(total, 0))

    def _animate(self) -> None:
        position = 10
        direction = 1
        while not self._stop.wait(0.3):
            elapsed = int(monotonic() - self._started)
            with self._lock:
                stage = self._stage
            if stage is None or stage[2] == 0:
                position += direction * 5
                if position >= 85 or position <= 10:
                    direction *= -1
                self._bar.value = position
                self._status.value = (
                    f"{self._label}: en curso · {elapsed} s (sin porcentaje disponible)"
                )
            else:
                name, done, total = stage
                self._bar.value = min(100, round(100 * done / total))
                self._status.value = (
                    f"{self._label}: {name} {done}/{total} · {elapsed} s"
                )

    def finish(self, *, failed: bool) -> None:
        self._stop.set()
        self._thread.join(timeout=1)
        elapsed = int(monotonic() - self._started)
        if failed:
            self._bar.bar_style = "danger"
            self._status.value = f"{self._label}: interrumpido tras {elapsed} s"
        else:
            self._bar.value = 100
            self._bar.bar_style = "success"
            self._status.value = f"{self._label}: completado en {elapsed} s"


@contextmanager
def notebook_progress(label: str) -> Iterator[NotebookProgress]:
    """Mantiene visible la barra mientras una celda espera al navegador o a IA."""
    progress = NotebookProgress(label)
    try:
        yield progress
    except BaseException:
        progress.finish(failed=True)
        raise
    else:
        progress.finish(failed=False)

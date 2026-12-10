"""La barra termina en éxito o error sin mostrar datos de la oferta."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from IPython import display as ipython_display

from job_helper.bootstrap.notebook_progress import notebook_progress


def test_notebook_progress_shows_real_counter_and_completes(monkeypatch):
    shown = Mock()
    monkeypatch.setattr(ipython_display, "display", shown)

    with notebook_progress("Paso 3") as progress:
        progress.update("Búsquedas", 1, 3)

    assert shown.call_count == 1
    assert progress._bar.value == 100
    assert progress._bar.bar_style == "success"
    assert "completado" in progress._status.value


def test_notebook_progress_marks_failure_without_error_details(monkeypatch):
    monkeypatch.setattr(ipython_display, "display", Mock())

    with pytest.raises(RuntimeError, match="dato privado"):
        with notebook_progress("Paso 5") as progress:
            raise RuntimeError("dato privado")

    assert progress._bar.bar_style == "danger"
    assert "dato privado" not in progress._status.value

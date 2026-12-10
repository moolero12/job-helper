"""Pruebas del notebook `notebooks/daily_shortlist.ipynb` (issue #28, TASK-05).

El notebook se prueba de dos formas: su JSON y sus imports se leen como texto y
con `ast`, y sus celdas de código se ejecutan con un `job_helper.bootstrap`
falso. Así no se abre Chrome, ni Qdrant, ni LinkedIn, y la salida se compara
con lo que el notebook imprime.
"""

from __future__ import annotations

import ast
import importlib
import json
import sys
import types
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest

import job_helper
from job_helper.application.browser_session import BrowserSessionError
from job_helper.domain.fit_score import FitScore
from job_helper.domain.modality import Modality
from job_helper.domain.shortlist import ScoredOffer, Shortlist

REPO_ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = REPO_ROOT / "notebooks" / "daily_shortlist.ipynb"
GENERIC_MESSAGE = (
    "No se pudo listar las ofertas por un error técnico. "
    "Revisa la configuración local y vuelve a intentarlo."
)
SECRET = "secreto-ficticio-28-en-error-tecnico"
SUBSCORE_LABELS = (
    "Encaje del stack",
    "Nivel de seniority",
    "Modalidad y ubicación",
    "Salario",
    "Confianza de la empresa",
    "Tamaño de empresa",
)

real_bootstrap = importlib.import_module("job_helper.bootstrap.list_daily_shortlist")


def _load_notebook() -> dict[str, Any]:
    return json.loads(NOTEBOOK.read_text(encoding="utf-8"))


def _code_cells() -> list[dict[str, Any]]:
    return [cell for cell in _load_notebook()["cells"] if cell["cell_type"] == "code"]


def _source(cell: dict[str, Any]) -> str:
    return "".join(cell["source"])


def _offer(position: int, total: int) -> ScoredOffer:
    fit = FitScore(
        stack_fit=80,
        seniority=70,
        modality_and_location=60,
        salary=50,
        company_trust=40,
        company_size=30,
        total=total,
    )
    return ScoredOffer(
        linkedin_id=f"id-{position}",
        title=f"Oferta {position}",
        company=f"Empresa {position}",
        modality=Modality.REMOTE,
        url=f"https://www.linkedin.test/jobs/{position}",
        location="Madrid" if position % 2 else None,
        company_trust_signals=("verified_page", "company_age"),
        company_size=(10, 50),
        fit=fit,
    )


class FakeBootstrap:
    """Doble de `job_helper.bootstrap`: registra llamadas y lanza errores."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result: Shortlist = Shortlist(offers=())
        self.error: BaseException | None = None
        self.first_login_calls: list[object] = []
        self.first_login_error: BaseException | None = None
        self.progress_labels: list[str] = []
        self.job: Any = None
        self.application_calls: list[dict[str, Any]] = []

    def NotebookProgress(self, label: str):  # noqa: N802 - API simulada del notebook
        self.progress_labels.append(label)
        return types.SimpleNamespace(update=lambda *_: None, finish=lambda **_: None)

    def start_daily_shortlist(self, **kwargs: Any):
        self.calls.append(kwargs)
        if self.job is not None:
            return self.job
        error = self.error
        message = (
            error.message
            if isinstance(error, real_bootstrap.DailyShortlistError)
            else GENERIC_MESSAGE
            if error is not None
            else None
        )
        state = types.SimpleNamespace(
            shortlist=None if message else self.result,
            opened=5,
            complete=True,
            error=message,
        )
        return types.SimpleNamespace(snapshot=lambda: state)

    def notebook_progress(self, label: str):
        self.progress_labels.append(label)
        return nullcontext(types.SimpleNamespace(update=lambda *_: None))

    def generate_application_document(self, **kwargs: Any) -> None:
        self.application_calls.append(kwargs)

    def list_daily_shortlist(self, **kwargs: Any) -> Shortlist:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result

    def first_login(self) -> None:
        self.first_login_calls.append(object())
        if self.first_login_error is not None:
            raise self.first_login_error

    def as_module(self) -> types.ModuleType:
        module = types.ModuleType("job_helper.bootstrap")
        module.list_daily_shortlist = self.list_daily_shortlist  # type: ignore[attr-defined]
        module.first_login = self.first_login  # type: ignore[attr-defined]
        module.notebook_progress = self.notebook_progress  # type: ignore[attr-defined]
        module.NotebookProgress = self.NotebookProgress  # type: ignore[attr-defined]
        module.start_daily_shortlist = self.start_daily_shortlist  # type: ignore[attr-defined]
        module.generate_application_document = self.generate_application_document  # type: ignore[attr-defined]
        module.ApplicationDocumentError = Exception  # type: ignore[attr-defined]
        module.DailyShortlistError = real_bootstrap.DailyShortlistError  # type: ignore[attr-defined]
        return module


@pytest.fixture
def fake_bootstrap(monkeypatch: pytest.MonkeyPatch) -> FakeBootstrap:
    fake = FakeBootstrap()
    module = fake.as_module()
    monkeypatch.setitem(sys.modules, "job_helper.bootstrap", module)
    monkeypatch.setattr(job_helper, "bootstrap", module, raising=False)
    return fake


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Raíz ficticia con `pyproject.toml`, `profile.md` y `criteria.yaml`."""
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (tmp_path / "profile.md").write_text("perfil ficticio\n", encoding="utf-8")
    (tmp_path / "criteria.yaml").write_text("criterios: ficticios\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _run_cells(
    *indexes: int,
    capsys: pytest.CaptureFixture[str],
    namespace: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """Ejecuta las celdas de código indicadas, en orden, en un solo espacio."""
    cells = _code_cells()
    if namespace is None:
        namespace = {"__name__": "__notebook_daily_shortlist__"}
    capsys.readouterr()
    for index in indexes:
        exec(compile(_source(cells[index]), f"celda-{index}", "exec"), namespace)
    return namespace, capsys.readouterr().out


def _validate_and_run(
    *,
    capsys: pytest.CaptureFixture[str],
) -> tuple[dict[str, Any], str]:
    """Ejecuta preparación, shortlist y resultados; quita la línea de validación."""
    namespace, out = _run_cells(0, 2, 3, capsys=capsys)
    return namespace, out.replace("Ficheros locales listos.\n", "")


def test_muestra_hasta_cinco_ofertas_con_subpuntuaciones(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Escenario 1: hasta cinco ofertas, con subpuntuaciones, total y señales."""
    fake_bootstrap.result = Shortlist(
        offers=tuple(_offer(position, 90 - position) for position in range(1, 6)),
    )

    _, out = _validate_and_run(capsys=capsys)

    assert len(fake_bootstrap.calls) == 1
    assert fake_bootstrap.progress_labels == ["Paso 3 · Buscar ofertas"]
    for position in range(1, 6):
        assert f"{position}. Oferta {position} — Empresa {position}" in out
    assert out.count("Total:") == 5
    for label in SUBSCORE_LABELS:
        assert out.count(f"{label}:") == 5
    assert "Señales de confianza: verified_page, company_age" in out
    assert "URL: https://www.linkedin.test/jobs/1" in out
    assert out.index("Oferta 1 ") < out.index("Oferta 5 ")
    assert "Traceback" not in out


def test_paso_4_espera_cinco_aperturas_y_paso_5_usa_la_lista_mostrada(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = Shortlist(offers=(_offer(1, 80), _offer(2, 70)))
    later = Shortlist(offers=(_offer(3, 90), _offer(1, 80)))
    state = types.SimpleNamespace(shortlist=None, opened=4, complete=False, error=None)
    fake_bootstrap.job = types.SimpleNamespace(snapshot=lambda: state)

    namespace, out = _validate_and_run(capsys=capsys)
    assert "Ofertas abiertas: 4" in out
    assert namespace["shortlist"] is None

    state.shortlist = first
    state.opened = 5
    namespace, out = _run_cells(3, capsys=capsys, namespace=namespace)
    assert "Provisional:" in out
    assert namespace["shortlist"] is first

    state.shortlist = later
    _run_cells(4, capsys=capsys, namespace=namespace)
    assert fake_bootstrap.application_calls[0]["shortlist"] is first
    assert fake_bootstrap.application_calls[0]["offer_number"] == 1

    namespace, out = _run_cells(3, capsys=capsys, namespace=namespace)
    assert namespace["shortlist"] is later
    assert "Oferta 3" in out


def test_sesion_cerrada_muestra_mensaje_sin_traza(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Escenario 2 y CB-03: el mensaje de `BrowserSessionError` llega sin traza."""
    message = str(
        BrowserSessionError(
            message="No hay sesión de LinkedIn iniciada.",
            hint="Inicia sesión en la ventana de Chrome y vuelve a ejecutar.",
        )
    )
    fake_bootstrap.error = real_bootstrap.DailyShortlistError(message)

    _, out = _validate_and_run(capsys=capsys)

    assert message in out
    assert "Traceback" not in out
    assert "BrowserSessionError" not in out


def test_validacion_nombra_fichero_ausente(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Escenario 4: si falta `profile.md`, lo nombra y no ejecuta la shortlist."""
    (project / "profile.md").unlink()

    namespace, out = _validate_and_run(capsys=capsys)

    assert "profile.md" in out
    assert "criteria.yaml" not in out
    assert namespace["READY"] is False
    assert fake_bootstrap.calls == []


def test_validacion_sin_pyproject_no_ejecuta_la_shortlist(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CB-01: sin `pyproject.toml`, se avisa y no se ejecuta la shortlist."""
    (project / "pyproject.toml").unlink()

    namespace, out = _validate_and_run(capsys=capsys)

    assert "pyproject.toml" in out
    assert namespace["READY"] is False
    assert fake_bootstrap.calls == []


def test_error_tecnico_no_muestra_detalles(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Escenario 5 y CB-05: un error técnico con secreto sale con texto genérico."""
    fake_bootstrap.error = RuntimeError(f"fallo con {SECRET} en la clave")

    _, out = _validate_and_run(capsys=capsys)

    assert GENERIC_MESSAGE in out
    assert SECRET not in out
    assert "Traceback" not in out
    assert "RuntimeError" not in out


def test_shortlist_vacia_avisa_sin_error(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Escenario 6 y CB-06: sin ofertas sobre el umbral se avisa, sin error."""
    fake_bootstrap.result = Shortlist(offers=())

    _, out = _validate_and_run(capsys=capsys)

    assert "No hay ofertas que superen el umbral de encaje." in out
    assert "Traceback" not in out
    assert "error" not in out.lower()


def test_llamada_unica_con_environ_y_rutas_del_proyecto(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """RF-04: una sola llamada, con `os.environ` y las rutas de la raíz del proyecto."""
    import os

    _validate_and_run(capsys=capsys)

    assert len(fake_bootstrap.calls) == 1
    call = fake_bootstrap.calls[0]
    assert call["environ"] is os.environ
    assert call["profile_path"] == project / "profile.md"
    assert call["criteria_path"] == project / "criteria.yaml"
    assert call["data_dir"] == project / "data"


def test_importar_y_validar_no_llama_a_linkedin(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """RF-08: importar y validar no llaman a LinkedIn."""
    _run_cells(0, capsys=capsys)

    assert fake_bootstrap.calls == []


def test_notebook_solo_importa_bootstrap_y_no_tiene_salidas() -> None:
    """Escenario 7 y RF-02: imports acotados y sin salidas en el notebook."""
    notebook = _load_notebook()
    imported_from_job_helper: set[str] = set()

    for cell in _code_cells():
        for node in ast.walk(ast.parse(_source(cell))):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name == "os", alias.name
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                names = {alias.name for alias in node.names}
                if module == "job_helper":
                    assert names == {"bootstrap"}, names
                    imported_from_job_helper |= names
                else:
                    assert (module, names) == ("pathlib", {"Path"}), (module, names)

    assert imported_from_job_helper == {"bootstrap"}

    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            assert cell["outputs"] == [], "la celda tiene salidas guardadas"
            assert cell["execution_count"] is None, "la celda tiene número de ejecución"


def test_notebook_no_importa_capas_internas() -> None:
    """RF-02: ninguna celda de código importa dominio, aplicación ni infraestructura.

    Solo se miran las celdas de código: una celda de texto puede nombrar un
    módulo, por ejemplo el script de `open_chrome` que hay que ejecutar a mano.
    """
    notebook = _load_notebook()
    code = "\n".join(
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    )

    for forbidden in (
        "job_helper.domain",
        "job_helper.application",
        "job_helper.infrastructure",
    ):
        assert forbidden not in code


def test_notebook_tiene_las_celdas_previstas() -> None:
    """Orden: preparación, login, ejecución, resultados y candidatura."""
    cells = _load_notebook()["cells"]

    assert [cell["cell_type"] for cell in cells] == [
        "markdown",
        "markdown",
        "code",
        "markdown",
        "code",
        "markdown",
        "code",
        "markdown",
        "code",
        "markdown",
        "code",
        "markdown",
    ]
    assert "start_daily_shortlist(" in _source(cells[6])
    assert _source(cells[6]).count("start_daily_shortlist(") == 1
    assert _source(cells[4]).count("bootstrap.first_login()") == 1
    assert 'bootstrap.notebook_progress("Paso 5' in _source(cells[10])


def test_notebook_documenta_los_pasos_del_login_y_los_errores() -> None:
    """El texto del notebook explica el login a mano y el campo obligatorio."""
    markdown = "".join(
        _source(cell)
        for cell in _load_notebook()["cells"]
        if cell["cell_type"] == "markdown"
    ).lower()

    for expected in (
        "no termina hasta que cierres chrome",
        "mission control",
        "linkedin.com",
        "cierra chrome por completo",
        "desired_seniority",
        "data/run-block",
    ):
        assert expected in markdown


def test_celda_de_primer_login_se_ejecuta_a_parte(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """El primer login lo inicia la persona al ejecutar su celda, con un clic."""
    namespace, _ = _run_cells(0, 2, 3, capsys=capsys)
    assert fake_bootstrap.first_login_calls == []

    _, out = _run_cells(1, capsys=capsys, namespace=namespace)

    assert len(fake_bootstrap.first_login_calls) == 1
    assert "Inicia sesión en LinkedIn y cierra Chrome para continuar." in out


def test_celda_de_primer_login_muestra_mensajes_sin_traza(
    project: Path,
    fake_bootstrap: FakeBootstrap,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Errores conocidos y técnicos del primer login se muestran sin traza."""
    namespace, _ = _run_cells(0, capsys=capsys)
    message = "No se pudo arrancar el navegador."
    fake_bootstrap.first_login_error = real_bootstrap.DailyShortlistError(message)
    _, out = _run_cells(1, capsys=capsys, namespace=namespace)
    assert message in out

    fake_bootstrap.first_login_error = RuntimeError(f"fallo con {SECRET}")
    _, out = _run_cells(1, capsys=capsys, namespace=namespace)
    assert SECRET not in out
    assert "Traceback" not in out
    assert "No se pudo abrir el navegador para iniciar sesión." in out

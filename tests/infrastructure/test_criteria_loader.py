"""Pruebas de load_criteria y CriteriaLoadError (issue #8)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from yaml import YAMLError

from job_helper.domain.criteria import Criteria
from job_helper.domain.modality import Modality
from job_helper.domain.seniority import Seniority
from job_helper.infrastructure.storage.criteria import CriteriaLoadError, load_criteria
from job_helper.shared.errors import DomainError, Kind

ROOT = Path(__file__).resolve().parents[2]
CRITERIA_EXAMPLE = ROOT / "criteria.example.yaml"


def _read_example_document() -> dict[str, Any]:
    return yaml.safe_load(CRITERIA_EXAMPLE.read_text(encoding="utf-8"))


def _write_criteria(tmp_path: Path, name: str, document: dict[str, Any]) -> Path:
    path = tmp_path / name
    path.write_text(
        yaml.safe_dump(document, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return path


def _example_at(tmp_path: Path, name: str = "criteria.yaml") -> Path:
    return _write_criteria(tmp_path, name, _read_example_document())


def _assert_load_error(
    exc: CriteriaLoadError,
    *,
    path: Path,
    field: str,
    cause_type: type[BaseException] | tuple[type[BaseException], ...] | None,
    forbidden: tuple[str, ...] = (),
    required_in_message: tuple[str, ...] = (),
) -> None:
    assert exc.path == path
    assert exc.field == field
    if cause_type is None:
        assert exc.__cause__ is None
    else:
        assert isinstance(exc.__cause__, cause_type)
    message = str(exc)
    assert str(path) in message
    if field:
        assert field in message
    for text in required_in_message:
        assert text in message
    for text in forbidden:
        assert text not in message


def test_load_example_template() -> None:
    criteria = load_criteria(CRITERIA_EXAMPLE)
    assert isinstance(criteria, Criteria)
    assert criteria.searches[0].modalities == (Modality.REMOTE,)
    assert criteria.searches[1].modalities == (Modality.REMOTE, Modality.HYBRID)
    assert criteria.accepted_languages == ("español", "inglés")
    assert criteria.exclusions.required_languages == ()
    assert criteria.preferences.modality == Modality.REMOTE


def test_example_template_loads_desired_seniority_mid() -> None:
    criteria = load_criteria(CRITERIA_EXAMPLE)
    assert criteria.preferences.desired_seniority is Seniority.MID


def test_missing_desired_seniority_raises_with_field_name(tmp_path: Path) -> None:
    document = _read_example_document()
    del document["preferences"]["desired_seniority"]
    path = _write_criteria(tmp_path, "criteria.yaml", document)
    with pytest.raises(CriteriaLoadError) as exc_info:
        load_criteria(path)
    _assert_load_error(
        exc_info.value,
        path=path,
        field="preferences.desired_seniority",
        cause_type=ValidationError,
    )


@pytest.mark.parametrize("value", ["principal", "jr", "Senior"])
def test_desired_seniority_outside_the_three_levels_is_rejected(
    tmp_path: Path, value: str
) -> None:
    document = _read_example_document()
    document["preferences"]["desired_seniority"] = value
    path = _write_criteria(tmp_path, "criteria.yaml", document)
    with pytest.raises(CriteriaLoadError) as exc_info:
        load_criteria(path)
    _assert_load_error(
        exc_info.value,
        path=path,
        field="preferences.desired_seniority",
        cause_type=ValidationError,
        forbidden=(value,),
    )


def test_empty_modality_list(tmp_path: Path) -> None:
    document = _read_example_document()
    document["searches"][0]["modality"] = []
    path = _write_criteria(tmp_path, "criteria.yaml", document)
    criteria = load_criteria(path)
    assert criteria.searches[0].modalities == ()
    assert criteria.searches[1].modalities == (Modality.REMOTE, Modality.HYBRID)


def test_accepted_languages_stay_independent(tmp_path: Path) -> None:
    document = _read_example_document()
    document["accepted_languages"] = ["español"]
    document["exclusions"]["required_languages"] = ["alemán"]
    path = _write_criteria(tmp_path, "criteria.yaml", document)
    criteria = load_criteria(path)
    assert criteria.accepted_languages == ("español",)
    assert criteria.exclusions.required_languages == ("alemán",)


def test_default_path_reads_cwd_criteria_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _example_at(tmp_path, "criteria.yaml")
    monkeypatch.chdir(tmp_path)
    from_example = load_criteria(CRITERIA_EXAMPLE)
    from_cwd = load_criteria()
    assert from_cwd == from_example


def _touch_bytes(root: Path, name: str, payload: bytes) -> Path:
    path = root / name
    path.write_bytes(payload)
    return path


def _touch_text(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.write_text(text, encoding="utf-8")
    return path


def test_rubric_weights_surface_domain_error(tmp_path: Path) -> None:
    document = _read_example_document()
    document["rubric"]["stack_fit"] = 0
    path = _write_criteria(tmp_path, "criteria.yaml", document)
    with pytest.raises(CriteriaLoadError) as exc_info:
        load_criteria(path)
    exc = exc_info.value
    assert exc.field == "rubric"
    cause = exc.__cause__
    assert isinstance(cause, DomainError)
    assert cause.code == "rubric.weights_sum"
    assert cause.kind == Kind.VALIDATION
    assert cause.entity == "rubric"
    assert str(path) in str(exc)
    assert "rubric" in str(exc)


@pytest.mark.parametrize(
    ("case_id", "setup", "call_default", "cause_type", "forbidden"),
    [
        (
            "ausente",
            lambda root: root / "no-existe.yaml",
            False,
            FileNotFoundError,
            (),
        ),
        (
            "ausente-por-defecto",
            lambda root: root,
            True,
            FileNotFoundError,
            (),
        ),
        (
            "directorio",
            lambda root: (root / "carpeta").mkdir() or root / "carpeta",
            False,
            # Windows devuelve PermissionError al intentar leer un directorio.
            (IsADirectoryError, PermissionError),
            (),
        ),
        (
            "utf-8",
            lambda root: _touch_bytes(root, "bad-utf8.yaml", b"\xff"),
            False,
            UnicodeDecodeError,
            (),
        ),
        (
            "sintaxis",
            lambda root: _touch_text(root, "syntax.yaml", "searches: ["),
            False,
            YAMLError,
            (),
        ),
        (
            "raiz-lista",
            lambda root: _touch_text(root, "list-root.yaml", "- a\n"),
            False,
            None,
            (),
        ),
        (
            "raiz-escalar",
            lambda root: _touch_text(root, "scalar-root.yaml", "zz-sentinel\n"),
            False,
            None,
            ("zz-sentinel",),
        ),
        (
            "raiz-vacia",
            lambda root: _touch_text(root, "empty.yaml", ""),
            False,
            None,
            (),
        ),
    ],
    ids=[
        "ausente",
        "ausente-por-defecto",
        "directorio",
        "utf-8",
        "sintaxis",
        "raiz-lista",
        "raiz-escalar",
        "raiz-vacia",
    ],
)
def test_file_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case_id: str,
    setup: Callable[[Path], Path],
    call_default: bool,
    cause_type: type[BaseException] | tuple[type[BaseException], ...] | None,
    forbidden: tuple[str, ...],
) -> None:
    if call_default:
        monkeypatch.chdir(tmp_path)
        expected_path = Path("criteria.yaml")
        with pytest.raises(CriteriaLoadError) as exc_info:
            load_criteria()
    else:
        criteria_path = setup(tmp_path)
        expected_path = criteria_path
        with pytest.raises(CriteriaLoadError) as exc_info:
            load_criteria(criteria_path)
    _assert_load_error(
        exc_info.value,
        path=expected_path,
        field="",
        cause_type=cause_type,
        forbidden=forbidden,
    )


def _modality_patch(document: dict[str, Any], case_id: str) -> None:
    search0 = document["searches"][0]
    if case_id == "ausente":
        del search0["modality"]
    elif case_id == "ambas":
        search0["modalities"] = ["remote"]
    elif case_id == "solo-modalities":
        modality = search0.pop("modality")
        search0["modalities"] = [modality]
    elif case_id == "entero":
        search0["modality"] = 3
    elif case_id == "nulo":
        search0["modality"] = None
    elif case_id == "texto-ajeno":
        search0["modality"] = "teletrabajo"
    elif case_id == "elemento-ajeno":
        search0["modality"] = ["remote", "teletrabajo"]
    elif case_id == "elemento-no-texto":
        search0["modality"] = [1]
    elif case_id == "busqueda-no-mapeo":
        document["searches"][0] = "no-es-busqueda"
    elif case_id == "segunda-busqueda":
        del document["searches"][1]["modality"]


@pytest.mark.parametrize(
    ("case_id", "field", "cause_type", "forbidden"),
    [
        ("ausente", "searches.0.modality", None, ()),
        ("ambas", "searches.0.modality", None, ()),
        ("solo-modalities", "searches.0.modalities", None, ()),
        ("entero", "searches.0.modality", None, ()),
        ("nulo", "searches.0.modality", None, ()),
        ("texto-ajeno", "searches.0.modality", ValueError, ("teletrabajo",)),
        ("elemento-ajeno", "searches.0.modality.1", ValueError, ("teletrabajo",)),
        ("elemento-no-texto", "searches.0.modality.0", None, ()),
        ("busqueda-no-mapeo", "searches.0", None, ("no-es-busqueda",)),
        ("segunda-busqueda", "searches.1.modality", None, ()),
    ],
)
def test_modality_field(
    tmp_path: Path,
    case_id: str,
    field: str,
    cause_type: type[BaseException] | None,
    forbidden: tuple[str, ...],
) -> None:
    document = _read_example_document()
    _modality_patch(document, case_id)
    path = _write_criteria(tmp_path, "criteria.yaml", document)
    with pytest.raises(CriteriaLoadError) as exc_info:
        load_criteria(path)
    _assert_load_error(
        exc_info.value,
        path=path,
        field=field,
        cause_type=cause_type,
        forbidden=forbidden,
    )


def _model_patch(document: dict[str, Any], case_id: str) -> None:
    if case_id == "sin-idiomas-aceptados":
        del document["accepted_languages"]
        document["exclusions"]["required_languages"] = ["alemán"]
    elif case_id == "clave-desconocida":
        document["sorpresa"] = 1
    elif case_id == "preferencias-en-lista":
        document["preferences"]["modality"] = ["remote"]
    elif case_id == "limite-no-entero":
        document["limits"]["max_searches"] = "muchos"


@pytest.mark.parametrize(
    ("case_id", "field", "forbidden"),
    [
        ("sin-idiomas-aceptados", "accepted_languages", ("alemán",)),
        ("clave-desconocida", "sorpresa", ()),
        ("preferencias-en-lista", "preferences.modality", ()),
        ("limite-no-entero", "limits.max_searches", ("muchos",)),
    ],
)
def test_model_rejection(
    tmp_path: Path,
    case_id: str,
    field: str,
    forbidden: tuple[str, ...],
) -> None:
    document = _read_example_document()
    _model_patch(document, case_id)
    path = _write_criteria(tmp_path, "criteria.yaml", document)
    with pytest.raises(CriteriaLoadError) as exc_info:
        load_criteria(path)
    _assert_load_error(
        exc_info.value,
        path=path,
        field=field,
        cause_type=ValidationError,
        forbidden=forbidden,
    )

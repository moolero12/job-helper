"""Prueba del flujo de candidatura con una respuesta de chat ficticia."""

import io
import json
from unittest.mock import Mock

import pytest

from job_helper.bootstrap import ApplicationDocumentError, generate_application_document
from job_helper.domain.fit_score import FitScore
from job_helper.domain.shortlist import ScoredOffer, Shortlist
from job_helper.infrastructure.ai import application_chat
from job_helper.infrastructure.ai.semantic_memory import AiSettings


@pytest.fixture
def shortlist() -> Shortlist:
    offer = ScoredOffer(
        linkedin_id="123",
        title="Desarrollador Python",
        company="Empresa ficticia",
        modality="remote",
        url="https://www.linkedin.com/jobs/view/123",
        location=None,
        company_trust_signals=(),
        company_size=None,
        fit=FitScore(
            stack_fit=1,
            seniority=1,
            modality_and_location=1,
            salary=1,
            company_trust=1,
            company_size=1,
            total=1,
        ),
        description="Buscamos experiencia con Python y trabajo en equipo.",
    )
    return Shortlist(offers=(offer,))


@pytest.mark.parametrize("local", [False, True], ids=["shortlist", "oferta-local"])
def test_documentos_de_la_oferta_elegida(shortlist, tmp_path, monkeypatch, local):
    cv = tmp_path / "cv.md"
    cv.write_text("Desarrollé una API en Python.", encoding="utf-8")
    notes = tmp_path / "cultura.md"
    notes.write_text("La empresa publica que trabaja con mentoría.", encoding="utf-8")
    opener = Mock()
    opener.open.side_effect = [
        _chat_response("CV adaptado"),
        _chat_response("Carta de presentación"),
    ]
    monkeypatch.setattr(application_chat, "build_opener", lambda *_: opener)
    offer_path = None
    offer = shortlist.offers[0]
    if local:
        offer_path = tmp_path / "oferta.json"
        offer_path.write_text(
            json.dumps(
                {
                    "title": offer.title,
                    "company": offer.company,
                    "description": offer.description,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    parameters = dict(
        shortlist=None if local else shortlist,
        offer_number=0 if local else 1,
        environ={
            "OPENCODE_BASE_URL": "https://example.test/v1/",
            "OPENCODE_CHAT_MODEL": "modelo-ficticio",
            "OPENCODE_API_KEY": "clave-ficticia",
        },
        cv_path=cv,
        output_dir=tmp_path / "candidaturas",
        company_culture_path=notes,
        offer_path=offer_path,
    )

    with pytest.raises(ApplicationDocumentError, match="Genera primero"):
        generate_application_document(document="carta", **parameters)
    assert opener.open.call_count == 0

    adapted = generate_application_document(document="cv", **parameters)
    assert adapted.parent.parent == parameters["output_dir"]
    assert adapted.name == "cv-adaptado.md"
    if local:
        assert adapted.parent.name.startswith("manual-")
    else:
        assert adapted.parent.name == "123"
    assert adapted.read_text(encoding="utf-8") == "CV adaptado\n"
    adapted.write_text("CV revisado a mano.", encoding="utf-8")
    letter = generate_application_document(document="carta", **parameters)
    assert letter == adapted.with_name("carta-presentacion.md")
    assert letter.read_text(encoding="utf-8") == "Carta de presentación\n"

    cv_request, letter_request = [call.args[0] for call in opener.open.call_args_list]
    assert cv_request.full_url == "https://example.test/v1/chat/completions"
    assert cv_request.get_header("Authorization") == "Bearer clave-ficticia"
    assert _source_data(cv_request) == {
        "cv": "Desarrollé una API en Python.",
        "puesto": "Desarrollador Python",
        "empresa": "Empresa ficticia",
        "descripcion": shortlist.offers[0].description,
    }
    assert _source_data(letter_request) == {
        **_source_data(cv_request),
        "cv": "CV revisado a mano.",
        "notas_de_cultura": "La empresa publica que trabaja con mentoría.",
    }


def _chat_response(text: str) -> io.BytesIO:
    return io.BytesIO(
        json.dumps(
            {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}
        ).encode("utf-8")
    )


def test_document_timeout_reports_slow_model_without_exposing_source(monkeypatch):
    opener = Mock()
    opener.open.side_effect = TimeoutError("CV privado")
    monkeypatch.setattr(application_chat, "build_opener", lambda *_: opener)
    chat = application_chat.OpenCodeApplicationChat(
        AiSettings(base_url="http://127.0.0.1:11434/v1", api_key="local")
    )

    with pytest.raises(application_chat.ApplicationChatError) as error:
        chat.complete("Redacta el CV.", "CV privado")

    assert "tardó demasiado" in str(error.value)
    assert "CV privado" not in str(error.value)
    assert opener.open.call_args.kwargs["timeout"] == 600


def _source_data(request):
    return json.loads(json.loads(request.data)["messages"][1]["content"])

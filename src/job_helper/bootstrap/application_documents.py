"""Conecta el notebook con la redacción y el guardado local de candidaturas."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from job_helper.application.application_documents import (
    ApplicationOffer,
    DocumentType,
    draft_document,
)
from job_helper.domain.shortlist import Shortlist
from job_helper.infrastructure.ai.application_chat import (
    ApplicationChatError,
    OpenCodeApplicationChat,
)
from job_helper.infrastructure.ai.semantic_memory import AiSettings, AiSettingsError
from job_helper.infrastructure.storage.profile import (
    FileProfileSource,
    ProfileLoadError,
)


class ApplicationDocumentError(Exception):
    """Mensaje seguro para mostrar en el notebook."""


def generate_application_document(
    *,
    shortlist: Shortlist | None,
    offer_number: int,
    document: DocumentType,
    environ: Mapping[str, str],
    cv_path: Path,
    output_dir: Path,
    company_culture_path: Path | None = None,
    offer_path: Path | None = None,
) -> Path:
    """Genera un CV o una carta para una oferta de la shortlist o un fichero local."""
    if document not in ("cv", "carta"):
        raise ApplicationDocumentError('Elige "cv" o "carta".')
    if offer_path is None:
        offer_id, offer = _select_offer(shortlist, offer_number)
    else:
        offer_id, offer = _load_manual_offer(offer_path)

    folder = output_dir / offer_id
    adapted_cv = folder / "cv-adaptado.md"
    output = adapted_cv if document == "cv" else folder / "carta-presentacion.md"
    # La carta siempre parte del CV revisado que corresponde a esta oferta.
    source_cv = _load_text(
        cv_path if document == "cv" else adapted_cv,
        "Guarda primero el CV original como Markdown UTF-8."
        if document == "cv"
        else "Genera primero el CV adaptado para esta oferta.",
    )
    company_culture = ""
    if document == "carta" and company_culture_path is not None:
        company_culture = _load_text(
            company_culture_path, "Revisa el fichero Markdown de cultura de la empresa."
        )

    try:
        if not environ.get("OPENCODE_CHAT_MODEL", "").strip():
            raise AiSettingsError("Configura OPENCODE_CHAT_MODEL para redactar.")
        chat = OpenCodeApplicationChat(AiSettings.from_env(environ))
        result = draft_document(
            document=document,
            cv=source_cv,
            offer=offer,
            company_culture=company_culture,
            complete=chat.complete,
        )
        _save_document(output, result)
    except (AiSettingsError, ApplicationChatError) as error:
        raise ApplicationDocumentError(str(error)) from None
    except (OSError, UnicodeError):
        raise ApplicationDocumentError(
            "No se pudo guardar el borrador local."
        ) from None
    return output


def _select_offer(
    shortlist: Shortlist | None, offer_number: int
) -> tuple[str, ApplicationOffer]:
    if shortlist is None or not 1 <= offer_number <= len(shortlist.offers):
        raise ApplicationDocumentError("Elige un número de oferta del listado.")
    offer = shortlist.offers[offer_number - 1]
    if not offer.description or not offer.description.strip():
        raise ApplicationDocumentError("La oferta elegida no tiene descripción.")
    if not re.fullmatch(r"[0-9]+", offer.linkedin_id):
        raise ApplicationDocumentError("El identificador de la oferta no es válido.")
    return offer.linkedin_id, ApplicationOffer(
        offer.title, offer.company, offer.description
    )


def _load_manual_offer(path: Path) -> tuple[str, ApplicationOffer]:
    message = "Guarda la oferta en un JSON UTF-8 con title, company y description."
    raw = _load_text(path, message)
    try:
        data = json.loads(raw)
        fields = [data[key] for key in ("title", "company", "description")]
    except (ValueError, KeyError, TypeError):
        raise ApplicationDocumentError(message) from None
    if not all(isinstance(value, str) and value.strip() for value in fields):
        raise ApplicationDocumentError(message)
    # La misma oferta local conserva su carpeta entre la generación del CV y la carta.
    fingerprint = sha256(json.dumps(fields).encode("utf-8")).hexdigest()[:16]
    return f"manual-{fingerprint}", ApplicationOffer(*fields)


def _load_text(path: Path, error_message: str) -> str:
    try:
        return FileProfileSource(path).load()
    except ProfileLoadError:
        raise ApplicationDocumentError(error_message) from None


def _save_document(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Mantiene el borrador anterior si la escritura se interrumpe.
    with NamedTemporaryFile(dir=path.parent, delete=False) as staging:
        temporary = Path(staging.name)
    try:
        temporary.write_text(text + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

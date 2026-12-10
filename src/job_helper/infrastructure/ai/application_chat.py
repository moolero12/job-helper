"""Adaptador de chat de OpenCode para los borradores de candidatura."""

from __future__ import annotations

import json
from dataclasses import dataclass
from http.client import HTTPException
from urllib.request import HTTPRedirectHandler, Request, build_opener

from job_helper.infrastructure.ai.semantic_memory import AiSettings

_DOCUMENT_TIMEOUT_SECONDS = 600


class ApplicationChatError(Exception):
    """Error del proveedor que se puede mostrar sin exponer los datos enviados."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # El CV se envía únicamente al endpoint configurado.
        return None


@dataclass(frozen=True, slots=True)
class OpenCodeApplicationChat:
    settings: AiSettings

    def complete(self, instructions: str, source: str) -> str:
        body = json.dumps(
            {
                "model": self.settings.chat_model,
                "messages": [
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": source},
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        try:
            request = Request(
                f"{self.settings.base_url.rstrip('/')}/chat/completions",
                data=body,
                headers={
                    "Authorization": f"Bearer {self.settings.api_key}",
                    "Content-Type": "application/json",
                },
            )
            # Un CV completo tarda varios minutos cuando Ollama usa parte de la CPU.
            with build_opener(_NoRedirect()).open(
                request, timeout=_DOCUMENT_TIMEOUT_SECONDS
            ) as response:
                completion = json.load(response)
            choice = completion["choices"][0]
            content = choice["message"]["content"]
            if choice["finish_reason"] == "stop" and isinstance(content, str):
                if content.strip():
                    return content.strip()
        except TimeoutError:
            raise ApplicationChatError(
                "El modelo local tardó demasiado en redactar. Comprueba que Ollama "
                "sigue activo y vuelve a intentarlo."
            ) from None
        except (HTTPException, OSError, ValueError, KeyError, IndexError, TypeError):
            raise ApplicationChatError(
                "OpenCode no pudo completar la solicitud. Revisa la URL, la clave "
                "y el modelo de chat."
            ) from None

        raise ApplicationChatError("OpenCode no devolvió un borrador completo.")

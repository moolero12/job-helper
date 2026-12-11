"""Pruebas del puerto `OfferSource` (escenario 8, RF-08, RNF-02).

Satisfacción estructural: `OfferSource` es un `Protocol` comprobable en tiempo
de ejecución y `LinkedInJobSearch` lo satisface sin herencia nominal. El test
de aplicación importa el adaptador de infraestructura solo para comprobar la
satisfacción; los contratos de `lint-imports` limitan los imports del paquete
`job_helper`, no los de sus tests.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import Protocol

from job_helper.application.offer_source import OfferSource
from job_helper.infrastructure.browser.linkedin_jobs import LinkedInJobSearch


class _AnotherSource:
    """Cumple el puerto de forma puramente estructural, sin declararlo."""

    def collect_offers(
        self,
        urls: object,
        *,
        criteria: object,
        seen_ids: object,
        brake: object,
        budget: object,
        on_opened: object = None,
    ) -> tuple[tuple[object, ...], object]:
        del urls, criteria, seen_ids, brake, on_opened
        return (), budget


class _NoSource:
    """No define `collect_offers`: no puede satisfacer el puerto."""


def _shape(
    parameters: "dict[str, inspect.Parameter]",
) -> list[tuple[str, str, object]]:
    return [
        (name, parameter.kind.name, parameter.annotation)
        for name, parameter in parameters.items()
    ]


def test_offer_source_is_a_runtime_checkable_protocol() -> None:
    assert Protocol in OfferSource.__mro__

    # Comprobable en tiempo de ejecución: `isinstance` funciona y no lanza.
    assert isinstance(_AnotherSource(), OfferSource)
    assert not isinstance(_NoSource(), OfferSource)


def test_linkedin_job_search_structurally_satisfies_offer_source() -> None:
    adapter = LinkedInJobSearch(page=object())

    # Satisface el puerto reconocido por `isinstance`...
    assert isinstance(adapter, OfferSource)
    assert issubclass(LinkedInJobSearch, OfferSource)

    # ... sin herencia nominal: el adaptador no declara el puerto como base.
    assert OfferSource not in LinkedInJobSearch.__mro__
    assert OfferSource not in getattr(LinkedInJobSearch, "__orig_bases__", ())

    # Mismas firmas: nombre, clase de parámetro y anotaciones.
    port = inspect.signature(OfferSource.collect_offers)
    method = inspect.signature(LinkedInJobSearch.collect_offers)
    assert _shape(method.parameters) == _shape(port.parameters)
    assert method.return_annotation == port.return_annotation

    # Un doble propio también satisface el puerto: la satisfacción es
    # estructural, no reservada al adaptador de LinkedIn.
    assert isinstance(_AnotherSource(), OfferSource)


def test_offer_source_port_does_not_import_infrastructure() -> None:
    path = Path(inspect.getsourcefile(OfferSource) or "")
    tree = ast.parse(path.read_text(encoding="utf-8"))

    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules.add(node.module)

    assert not [
        name for name in modules if name.startswith("job_helper.infrastructure")
    ]
    assert not [name for name in modules if name.split(".", 1)[0] == "playwright"]
    assert not hasattr(inspect.getmodule(OfferSource), "LinkedInJobSearch")

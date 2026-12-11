"""Pruebas de `job_card`: extracción pura de tarjetas mínimas (TASK-03).

Escenarios 9-14 y casos CB-01..CB-11, CB-24, CB-25, CB-27. HTML guardado como
fixture bajo `tests/fixtures/`, sin red ni LinkedIn real. Dominio puro; sin
Playwright. `JobOffer` sin cambios; `modality=unknown`; URL canónica.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from job_helper.domain.deduplication import deduplicate_offers
from job_helper.domain.job_card import (
    LINKEDIN_JOBS_VIEW_URL,
    extract_job_cards,
    jobs_view_url,
    linkedin_id_from_url,
)
from job_helper.domain.job_offer import JobOffer
from job_helper.domain.modality import Modality

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# Contrato de constantes y URL canónica (RF-11)


def test_linkedin_jobs_view_url_constant() -> None:
    assert LINKEDIN_JOBS_VIEW_URL == "https://www.linkedin.com/jobs/view/"


def test_jobs_view_url_canonical() -> None:
    assert jobs_view_url("123") == "https://www.linkedin.com/jobs/view/123"


# Escenario 10: ID desde `/jobs/view/<id>` (RF-11, CB-02, CB-03, CB-24, CB-25)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # Relativos `/jobs/view/<id>`
        ("/jobs/view/123", "123"),
        ("/jobs/view/123/", "123"),
        ("/jobs/view/123?x", "123"),
        ("/jobs/view/123?x=1", "123"),
        ("/jobs/view/123#frag", "123"),
        ("/jobs/view/123#", "123"),
        ("/jobs/view/123?", "123"),
        # CB-03: `<id>` hasta `/`, `?`, `#`; slug tras id
        ("/jobs/view/123/extra", "123"),
        ("/jobs/view/123/apply", "123"),
        # CB-24: absolutos http/https, con o sin www, `linkedin.com`
        ("https://www.linkedin.com/jobs/view/123", "123"),
        ("http://www.linkedin.com/jobs/view/123", "123"),
        ("https://linkedin.com/jobs/view/123", "123"),
        ("http://linkedin.com/jobs/view/123", "123"),
        ("https://www.linkedin.com/jobs/view/123/", "123"),
        # CB-24: `currentJobId`, `refId`, `tracking`, query, fragmento
        ("/jobs/view/123?currentJobId=999&refId=x&tracking=y", "123"),
        (
            "https://www.linkedin.com/jobs/view/123?currentJobId=1&refId=x&tracking=y",
            "123",
        ),
        # `<id>` no vacío; `<id>` son los caracteres hasta `/`, `?`, `#`
        ("/jobs/view/123abc", "123abc"),
        ("/jobs/view/abc", "abc"),
    ],
)
def test_linkedin_id_from_url_valid(url: str, expected: str) -> None:
    assert linkedin_id_from_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        # CB-25: `href` `None`, vacío, `#`, `javascript:`, `mailto:`
        None,
        "",
        "   ",
        "#",
        "javascript:void(0)",
        "javascript:/jobs/view/123",
        "mailto:alguien@example.com",
        # CB-02: `/jobs/view/` sin `<id>`, id vacío, truncado
        "/jobs/view/",
        "/jobs/view",
        "/jobs/view/?x=1",
        "/jobs/view/#frag",
        "/jobs/view//123",
        "/jobs/view//",
        # href no-`/jobs/view/` → otros enlaces ignorados
        "/other/123",
        "/jobs/search/?keywords=x",
        "https://www.linkedin.com/jobs/search/?keywords=x",
        "https://www.linkedin.com/in/alguien",
        "https://example.com/otra/cosa",
    ],
)
def test_linkedin_id_from_url_invalid(url: str | None) -> None:
    assert linkedin_id_from_url(url) is None


# Escenario 9: tarjeta mínima (RF-11, RF-12, RF-13)

PAGE = "linkedin_jobs_page.html"
PAGE_NO_CSS = "linkedin_jobs_page_no_css.html"
EMPTY_PAGE = "linkedin_jobs_empty.html"
NESTED = "linkedin_job_card_nested.html"


def test_extract_job_cards_minimal() -> None:
    offers = extract_job_cards(_fixture(PAGE))

    assert len(offers) == 3
    first = offers[0]
    assert isinstance(first, JobOffer)
    assert first.linkedin_id == "4100000001"
    assert first.title == "Ingeniero backend"
    assert first.company == "Ejemplo Software S.L."
    assert first.location == "Madrid, España"
    # RF-12: `modality=unknown`; la tarjeta mínima no informa modalidad.
    assert first.modality == Modality.UNKNOWN
    assert first.modality == "unknown"
    # URL canónica `https://www.linkedin.com/jobs/view/<id>`.
    assert first.url == "https://www.linkedin.com/jobs/view/4100000001"
    # No se rellenan `description`, `salary`, `seniority`, `contract_type`, `sector`.
    assert first.description is None
    assert first.salary is None
    assert first.seniority is None
    assert first.contract_type is None
    assert first.sector is None


def test_extract_job_cards_returns_tuple_of_job_offer() -> None:
    offers = extract_job_cards(_fixture(PAGE))
    assert isinstance(offers, tuple)
    assert all(isinstance(offer, JobOffer) for offer in offers)


def test_extract_job_cards_card_tags_and_title_inside_link() -> None:
    html = """
    <li><a href="/jobs/view/1">Título li</a><p>E1</p></li>
    <article><a href="/jobs/view/2">Título article</a><p>E2</p></article>
    <div><a href="/jobs/view/3">Título div</a><p>E3</p></div>
    <section><a href="/jobs/view/4">Título section</a><p>E4</p></section>
    """
    offers = extract_job_cards(html)
    assert [o.title for o in offers] == [
        "Título li",
        "Título article",
        "Título div",
        "Título section",
    ]
    assert [o.location for o in offers] == [None, None, None, None]


def test_extract_current_linkedin_button_cards_without_links() -> None:
    html = """
    <div role="button" componentkey="job-card-component-ref-4500809169">
      <div componentkey="job-card-component-ref-4500809169">
        <p><span aria-hidden="true">AI Builder</span></p>
        <p><span aria-hidden="true">Empresa Ejemplo</span></p>
        <p><span aria-hidden="true">Madrid y alrededores (Presencial)</span></p>
        <p>Publicado hace 1 hora</p>
      </div>
    </div>
    <div role="button" componentkey="job-card-component-ref-4500809170">
      <p><span aria-hidden="true">Backend Developer</span></p>
      <p>Otra Empresa</p><p>España (En remoto)</p>
    </div>
    """
    offers = extract_job_cards(html)
    assert [offer.linkedin_id for offer in offers] == ["4500809169", "4500809170"]
    assert offers[0].title == "AI Builder"
    assert offers[0].company == "Empresa Ejemplo"
    assert offers[0].location == "Madrid y alrededores (Presencial)"
    assert offers[0].url == "https://www.linkedin.com/jobs/view/4500809169"
    assert offers[1].title == "Backend Developer"
    assert offers[1].company == "Otra Empresa"
    assert offers[1].location == "España (En remoto)"


def test_current_card_precedes_selected_offer_link_with_same_id() -> None:
    html = """
    <div role="button" componentkey="job-card-component-ref-4500809169">
      <p><span aria-hidden="true">AI Builder</span></p>
      <p>Empresa Ejemplo</p><p>España (En remoto)</p>
    </div>
    <div><a href="/jobs/view/4500809169">Detalle abierto</a></div>
    """
    offers = extract_job_cards(html)
    assert len(offers) == 1
    assert offers[0].title == "AI Builder"
    assert offers[0].company == "Empresa Ejemplo"


def test_title_fallback_first_visible_line_when_anchor_has_no_text() -> None:
    html = (
        '<article><a href="/jobs/view/5"><img src="x.png" alt="foto"></a>'
        "<p>Título</p><p>Empresa</p><p>Ciudad</p></article>"
    )
    offer = extract_job_cards(html)[0]
    assert offer.title == "Título"
    assert offer.company == "Empresa"
    assert offer.location == "Ciudad"


def test_title_inside_view_link_preferred_over_other_lines() -> None:
    html = '<div><a href="/jobs/view/1">Título enlace</a><p>Empresa</p></div>'
    offer = extract_job_cards(html)[0]
    assert offer.title == "Título enlace"
    assert offer.company == "Empresa"
    assert offer.location is None


# CB-07: empresa no identificable → `company=""`, tarjeta conservada; `location`→None


def test_company_empty_string_location_none_card_kept() -> None:
    offers = extract_job_cards('<div><a href="/jobs/view/1">Título</a></div>')
    assert len(offers) == 1
    assert offers[0].company == ""
    assert offers[0].location is None
    assert offers[0].title == "Título"


def test_location_none_when_no_next_line_outside_anchor() -> None:
    html = '<div><a href="/jobs/view/1">Título</a><p>Empresa</p></div>'
    offer = extract_job_cards(html)[0]
    assert offer.company == "Empresa"
    assert offer.location is None


# Escenario 11: preferir enlace + texto visible a CSS frágil (RF-13)


def test_extract_job_cards_visible_text_not_fragile_css() -> None:
    with_css = extract_job_cards(_fixture(PAGE))
    without_css = extract_job_cards(_fixture(PAGE_NO_CSS))
    # Con clases CSS de LinkedIn o sin ellas → mismos resultados.
    assert with_css == without_css
    # No se exige ninguna clase CSS de LinkedIn.
    assert len(without_css) == 3


def test_extract_job_cards_ignores_linkedin_css_classes() -> None:
    plain = '<div><a href="/jobs/view/1">T</a><p>E</p><p>C</p></div>'
    classed = (
        '<div class="jobs-search-results__list-item occludable-update" '
        'data-job-id="1" data-entity-urn="urn:li:jobPosting:1">'
        '<a class="job-card-container__link job-card-list__title" '
        'href="/jobs/view/1"><span class="x">T</span></a>'
        '<span class="job-card-container__company-name">E</span>'
        '<span class="job-card-container__location">C</span></div>'
    )
    assert extract_job_cards(plain) == extract_job_cards(classed)


def test_visible_text_collapses_whitespace_dom_order() -> None:
    html = (
        '<div><a href="/jobs/view/1">  Título\n   con   espacios  </a>'
        "<p>\n  Empresa   real\n</p><p>Ciudad</p></div>"
    )
    offer = extract_job_cards(html)[0]
    assert offer.title == "Título con espacios"
    assert offer.company == "Empresa real"
    assert offer.location == "Ciudad"


# CB-10: texto solo en `script`/`style`/`noscript`, `aria-hidden`, `hidden`,
# `display:none`, `type=hidden` → ignorado


def test_hidden_text_ignored() -> None:
    html = """<div class="card">
      <a href="/jobs/view/100"><span hidden>oculto</span>Real title</a>
      <p>Empresa real</p>
      <p>Ciudad real</p>
      <script>ignorado script</script>
      <style>.x{color:red}</style>
      <noscript>ignorado noscript</noscript>
      <p hidden>linea hidden</p>
      <p hidden="hidden">linea hidden2</p>
      <p aria-hidden="true">linea aria-hidden</p>
      <p style="display:none">linea display none</p>
      <p style="DISPLAY: NONE">linea display none 2</p>
      <span style="display: none !important">oculto important</span>
      <span type="hidden">oculto type hidden</span>
      <input type="hidden" value="oculto">
    </div>"""
    offers = extract_job_cards(html)
    assert len(offers) == 1
    offer = offers[0]
    assert offer.title == "Real title"
    assert offer.company == "Empresa real"
    assert offer.location == "Ciudad real"


def test_text_only_in_hidden_or_script_ignored() -> None:
    html = (
        '<div><a href="/jobs/view/1"><span aria-hidden="true">Oculto</span>Título</a>'
        "<script>EmpresaScript</script><style>.e{}</style>"
        "<noscript>CiudadNoscript</noscript>"
        '<p hidden>EmpresaHidden</p><p style="display:none">CiudadDisplayNone</p>'
        "<p>Empresa real</p><p>Ciudad real</p></div>"
    )
    offer = extract_job_cards(html)[0]
    assert offer.title == "Título"
    assert offer.company == "Empresa real"
    assert offer.location == "Ciudad real"


# CB-08: tarjeta anidada → se usa la más interna que contiene el enlace;
# no se duplica la oferta


def test_nested_card_innermost_wins_no_duplicate() -> None:
    offers = extract_job_cards(_fixture(NESTED))
    assert len(offers) == 1
    offer = offers[0]
    assert offer.linkedin_id == "4242"
    assert offer.title == "Backend"
    assert offer.company == "Acme"
    assert offer.location == "Madrid"
    assert offer.url == "https://www.linkedin.com/jobs/view/4242"


# Escenario 12: dedup (RF-14, CB-09) y CB-27


def test_extract_job_cards_deduplicate_first_wins() -> None:
    html = """
    <div><a href="/jobs/view/1">Primero</a><p>E1</p></div>
    <div><a href="/jobs/view/1">Segundo</a><p>E2</p></div>
    <div><a href="/jobs/view/2">Otro</a><p>E3</p></div>
    """
    offers = extract_job_cards(html)
    assert [o.linkedin_id for o in offers] == ["1", "2"]
    assert offers[0].title == "Primero"
    assert len(offers) == len({o.linkedin_id for o in offers})


def test_extract_job_cards_deduplicate_saved_fixture() -> None:
    offers = extract_job_cards(_fixture(PAGE))
    ids = [o.linkedin_id for o in offers]
    assert ids == ["4100000001", "4100000002", "4100000003"]
    assert len(ids) == len(set(ids))


def test_deduplicate_offers_seen_ids_not_mutated() -> None:
    html = '<div><a href="/jobs/view/1">T</a><p>E</p></div>'
    offers = extract_job_cards(html)
    seen = {"2", "3"}
    seen_copy = seen.copy()
    result = deduplicate_offers(offers, seen)
    assert [o.linkedin_id for o in result] == ["1"]
    assert seen == seen_copy
    # `seen_ids` con el id ya visto → no se repite.
    assert deduplicate_offers(offers, {"1"}) == ()
    # `seen_ids` vacío → se conserva la primera.
    assert deduplicate_offers(offers, set()) == offers


def test_extract_job_cards_uses_empty_seen_ids() -> None:
    html = """
    <div><a href="/jobs/view/1">Primero</a></div>
    <div><a href="/jobs/view/1">Segundo</a></div>
    """
    # Equivale a `deduplicate_offers(..., seen_ids=set())`.
    assert extract_job_cards(html) == deduplicate_offers(extract_job_cards(html), set())


# Escenario 13: orden del documento preservado (RF-14)


def test_extract_job_cards_document_order() -> None:
    html = """
    <section><a href="/jobs/view/3">C</a></section>
    <li><a href="/jobs/view/1">A</a></li>
    <article><a href="/jobs/view/4">D</a></article>
    <div><a href="/jobs/view/2">B</a></div>
    """
    assert [o.linkedin_id for o in extract_job_cards(html)] == ["3", "1", "4", "2"]


def test_extract_job_cards_document_order_saved_fixture() -> None:
    offers = extract_job_cards(_fixture(PAGE))
    assert [o.linkedin_id for o in offers] == [
        "4100000001",
        "4100000002",
        "4100000003",
    ]
    assert [o.title for o in offers] == [
        "Ingeniero backend",
        "Desarrolladora full stack",
        "Data Engineer",
    ]


# Escenario 14: página sin resultados (RF-14, CB-01) + CB-02


def test_extract_job_cards_empty_page() -> None:
    assert extract_job_cards(_fixture(EMPTY_PAGE)) == ()


@pytest.mark.parametrize(
    "html",
    [
        "",
        "   ",
        "<html><body>Sin resultados</body></html>",
        "<html><body><p>No se han encontrado ofertas.</p></body></html>",
        # sin enlaces `/jobs/view/`
        '<div class="job-card"><a href="/jobs/search/?keywords=x">x</a></div>',
        '<div class="job-card"><a href="https://www.linkedin.com/in/x">x</a></div>',
        "<div>Texto sin enlaces</div>",
    ],
)
def test_extract_job_cards_no_results_empty_tuple(html: str) -> None:
    assert extract_job_cards(html) == ()


@pytest.mark.parametrize(
    "href",
    [
        "/jobs/view/",  # `/jobs/view/` sin `<id>`
        "/jobs/view",  # truncado
        "/jobs/view/?x=1",  # id vacío
        "/jobs/view/#frag",  # id vacío
        "/jobs/view//",  # id vacío
        "javascript:void(0)",  # no-`/jobs/view/`
        "mailto:a@b.c",  # no-`/jobs/view/`
        "#",  # no-`/jobs/view/`
        "",  # href vacío
        "/jobs/search/?keywords=x",  # no-`/jobs/view/`
    ],
)
def test_card_without_valid_id_discarded(href: str) -> None:
    html = f'<div class="job-card"><a href="{href}">Texto</a><p>Empresa</p></div>'
    assert extract_job_cards(html) == ()


def test_anchor_without_href_or_null_href_discarded() -> None:
    no_attr = "<div><a>Texto</a><p>Empresa</p></div>"
    null_attr = "<div><a href>Texto</a><p>Empresa</p></div>"
    empty_attr = '<div><a href="">Texto</a><p>Empresa</p></div>'
    assert extract_job_cards(no_attr) == ()
    assert extract_job_cards(null_attr) == ()
    assert extract_job_cards(empty_attr) == ()


# RNF-01 / RF-12 / RF-22: dominio puro sin E/S; `JobOffer` sin cambios


def test_job_offer_frozen_extra_forbid() -> None:
    offers = extract_job_cards(_fixture(PAGE))
    offer = offers[0]
    assert offer.model_config["frozen"] is True
    assert offer.model_config["extra"] == "forbid"
    with pytest.raises(Exception):  # noqa: B017,PT011
        offer.title = "cambio"  # type: ignore[misc]


def test_no_personal_data_or_extra_fields_collected() -> None:
    offers = extract_job_cards(_fixture(PAGE))
    allowed = {
        "linkedin_id",
        "title",
        "company",
        "location",
        "modality",
        "url",
        "description",
        "hiring_contact",
        "salary",
        "seniority",
        "contract_type",
        "sector",
        "company_trust_signals",
        "company_size",
    }
    for offer in offers:
        assert set(offer.model_dump()) == allowed
        assert offer.description is None
        # RF-05: la tarjeta no rellena el contacto de contratación.
        assert offer.hiring_contact is None
        assert offer.salary is None
        assert offer.seniority is None
        assert offer.contract_type is None
        assert offer.sector is None

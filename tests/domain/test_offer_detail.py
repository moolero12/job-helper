"""Pruebas de `offer_detail`: extracción pura del detalle (RF-04, RF-09).

Escenarios 3 y 4 y casos CB-01 y CB-06 sobre cadenas HTML: dominio sin dobles,
sin red y sin Playwright. Los criterios de visibilidad son los de la tarjeta:
se ignoran `script`, `style`, `noscript`, `aria-hidden`, `hidden`,
`display:none` y `type=hidden`; espacios colapsados, en orden del DOM. Las
secciones se reconocen por el texto visible de los encabezados, no por clases
CSS de LinkedIn.
"""

from __future__ import annotations

import pytest

from job_helper.domain.offer_detail import OfferDetail, extract_offer_detail

# Escenario 3: detalle completo → descripción y contacto rellenos


DETAIL_FULL = """<main>
  <div class="ticket">
    <h1>Ingeniero backend</h1>
    <p>Ejemplo Software S.L. · Madrid, España</p>
  </div>
  <h2>Descripción</h2>
  <div class="description">
    <p>Diseñar   y mantener
    APIs HTTP en Python.</p>
    <ul><li>Python</li><li>FastAPI</li></ul>
  </div>
  <h2>Beneficios</h2>
  <p>Teletrabajo total.</p>
  <h2>Conoce al equipo de contratación</h2>
  <div class="team">
    <p>Lucía Fernández · Responsable de selección</p>
    <p>Marco Díaz · Talento técnico</p>
  </div>
  <h2>Acerca de la empresa</h2>
  <p>Ejemplo Software S.L. hace productos.</p>
</main>"""


def test_detail_with_team_block_fills_description_and_hiring_contact() -> None:
    detail = extract_offer_detail(DETAIL_FULL)

    assert isinstance(detail, OfferDetail)
    assert detail.description == (
        "Diseñar y mantener APIs HTTP en Python. Python FastAPI"
    )
    assert detail.hiring_contact == (
        "Lucía Fernández · Responsable de selección Marco Díaz · Talento técnico"
    )
    # El texto de las secciones vecinas no entra en ningún campo.
    assert "Teletrabajo total." not in detail.description
    assert "Teletrabajo total." not in detail.hiring_contact
    assert "Acerca de la empresa" not in detail.description
    assert "Ejemplo Software S.L. hace productos." not in detail.hiring_contact
    # El encabezado no forma parte del cuerpo de su sección.
    assert "Conoce al equipo" not in detail.description


# Escenario 4: sin bloque de equipo → contacto None


DETAIL_NO_TEAM = """<main>
  <h2>Descripción</h2>
  <div class="description">
    <p>Desarrollar servicios en Python.</p>
  </div>
  <h2>Requisitos</h2>
  <p>3 años de experiencia.</p>
</main>"""


def test_detail_without_team_block_leaves_hiring_contact_none() -> None:
    detail = extract_offer_detail(DETAIL_NO_TEAM)

    assert detail.description == "Desarrollar servicios en Python."
    assert detail.hiring_contact is None


def test_detail_uses_current_linkedin_about_job_heading() -> None:
    html = """<main>
      <h2>Acerca del empleo</h2>
      <p>Desarrollar APIs con PHP y Laravel.</p>
      <h2>Acerca de la empresa</h2>
      <p>Texto ajeno a la oferta.</p>
    </main>"""

    detail = extract_offer_detail(html)

    assert detail.description == "Desarrollar APIs con PHP y Laravel."
    assert "Texto ajeno" not in detail.description


def test_about_job_stops_before_page_language_selector() -> None:
    html = """<main><div>
      <div><h2>Acerca del empleo</h2></div>
      <div><p>Desarrollar APIs con PHP y Laravel.</p></div>
      <hr>
      <p>French German Italian Portuguese</p>
    </div></main>"""

    detail = extract_offer_detail(html)

    assert detail.description == "Desarrollar APIs con PHP y Laravel."


# CB-01: sin encabezado «Descripción», o sin texto visible bajo él → None


def test_detail_without_description_heading_leaves_none() -> None:
    html = """<main>
      <h2>Funciones</h2>
      <p>Diseñar APIs.</p>
      <h2>Conoce al equipo de contratación</h2>
      <p>Lucía Fernández · Responsable de selección</p>
    </main>"""
    detail = extract_offer_detail(html)

    assert detail.description is None
    # El contacto no depende de la descripción: sigue extraíble.
    assert detail.hiring_contact == "Lucía Fernández · Responsable de selección"


@pytest.mark.parametrize(
    "html",
    [
        # documento vacío o sin secciones
        "",
        "   ",
        "<html><body><p>Sin encabezados de sección.</p></body></html>",
        # el texto entre «Descripción» y el siguiente encabezado es solo oculto
        (
            "<h2>Descripción</h2>"
            '<p style="display:none">plantilla invisible</p>'
            "<script>var x = 'codigo';</script>"
            "<style>p{color:red}</style>"
            "<noscript>texto noscript</noscript>"
            "<h2>Beneficios</h2><p>Teletrabajo.</p>"
        ),
        # «Descripción» seguido enseguida de otro encabezado
        "<h2>Descripción</h2><h2>Beneficios</h2><p>Teletrabajo.</p>",
    ],
)
def test_description_none_without_heading_or_visible_text(html: str) -> None:
    assert extract_offer_detail(html).description is None


# CB-01 (corte de sección): la descripción termina en el siguiente encabezado


def test_description_ends_at_next_section_heading() -> None:
    html = """<main>
      <h2>Descripción</h2>
      <p>Primer párrafo.</p>
      <p>Segundo párrafo.</p>
      <h2>Beneficios</h2>
      <p>Teletrabajo total.</p>
    </main>"""
    detail = extract_offer_detail(html)

    assert detail.description == "Primer párrafo. Segundo párrafo."
    assert "Teletrabajo total." not in detail.description


# CB-06: bloque de equipo presente pero sin texto visible → contacto None


@pytest.mark.parametrize(
    "block",
    [
        # encabezado sin nada después
        "<h2>Conoce al equipo de contratación</h2>",
        # encabezado seguido enseguida de otro encabezado
        (
            "<h2>Conoce al equipo de contratación</h2>"
            "<h2>Acerca de la empresa</h2><p>Ejemplo Software S.L.</p>"
        ),
        # solo texto oculto bajo el encabezado
        (
            "<h2>Conoce al equipo de contratación</h2>"
            "<div hidden><p>Oculto del equipo</p></div>"
            '<p aria-hidden="true">aria oculto</p>'
        ),
    ],
)
def test_empty_team_block_leaves_hiring_contact_none(block: str) -> None:
    html = f"<h2>Descripción</h2><p>Desarrollar servicios.</p>{block}"
    detail = extract_offer_detail(html)

    assert detail.description == "Desarrollar servicios."
    assert detail.hiring_contact is None


# RF-04: criterios de visibilidad de la tarjeta aplicados al detalle


def test_hidden_elements_ignored_in_detail() -> None:
    html = """<main>
      <h2>Descripción</h2>
      <div class="description">
        <p>Python avanzado.</p>
        <span style="display: none !important">plantilla comercial</span>
        <span type="hidden">campo oculto</span>
        <input type="hidden" value="token">
        <p hidden>fila hidden</p>
        <p aria-hidden="true">fila aria-hidden</p>
        <script>ignorado script</script>
        <style>.x{color:red}</style>
        <noscript>ignorado noscript</noscript>
      </div>
      <h2>Conoce al equipo de contratación</h2>
      <div class="team">
        <p>Ana López · Talento</p>
        <p hidden>Oculto</p>
        <span style="display:none">Oculto también</span>
      </div>
    </main>"""
    detail = extract_offer_detail(html)

    assert detail.description == "Python avanzado."
    assert detail.hiring_contact == "Ana López · Talento"


def test_ignored_headings_do_not_cut_the_section() -> None:
    # Un encabezado oculto no corta la descripción: no existe como encabezado
    # visible y su texto se ignora igual que el resto del contenido oculto.
    html = """<main>
      <h2>Descripción</h2>
      <p>Primer párrafo.</p>
      <h2 hidden>Beneficios</h2>
      <p>Segundo párrafo.</p>
    </main>"""
    detail = extract_offer_detail(html)

    assert detail.description == "Primer párrafo. Segundo párrafo."


# RF-04: identificación por texto visible de los encabezados, no por CSS


def test_sections_recognized_by_visible_heading_text_not_css() -> None:
    plain = """
      <h2>Descripción</h2>
      <p>Desarrollar APIs.</p>
      <h2>Conoce al equipo de contratación</h2>
      <p>Lucía Fernández · Responsable de selección</p>
    """
    classed = """
      <div class="show-more-less-html__markup">
        <h2 class="sr-only-only-heading" data-control-name="description">
          Descripción</h2>
        <p class="description__text">Desarrollar APIs.</p>
      </div>
      <section class="hiring-team-module">
        <h3 class="hiring-team-module__title"
            data-control-name="hiring_team">Conoce al equipo de contratación</h3>
        <div class="hiring-team-card">
          <span class="hiring-team-card__name">Lucía Fernández</span>
          <span>· Responsable de selección</span>
        </div>
      </section>
    """
    assert extract_offer_detail(classed) == extract_offer_detail(plain)


def test_heading_role_attribute_counts_as_section_heading() -> None:
    html = """
      <div role="heading" aria-level="2">Descripción</div>
      <p>Desarrollar APIs.</p>
      <div role="heading" aria-level="2">Beneficios</div>
      <p>Teletrabajo total.</p>
    """
    assert extract_offer_detail(html).description == "Desarrollar APIs."


def test_heading_text_matched_normalized_case_and_accents() -> None:
    html = """<main>
      <h2>DESCRIPCION</h2>
      <p>Desarrollar APIs.</p>
      <h2>CONOCE AL EQUIPO DE CONTRATACION</h2>
      <p>Lucía Fernández · Responsable de selección</p>
    </main>"""
    detail = extract_offer_detail(html)

    assert detail.description == "Desarrollar APIs."
    assert detail.hiring_contact == "Lucía Fernández · Responsable de selección"


# RNF-01: regla pura — sin entrada ni salida, misma salida con misma cadena


def test_extract_is_pure_and_returns_optional_texts() -> None:
    detail = extract_offer_detail(DETAIL_FULL)

    assert extract_offer_detail(DETAIL_FULL) == detail
    assert detail.model_config["frozen"] is True
    assert detail.model_config["extra"] == "forbid"
    assert set(detail.model_dump()) == {
        "description",
        "hiring_contact",
        "company_trust_signals",
        "company_size",
    }
    assert isinstance(detail.description, str)
    assert isinstance(detail.hiring_contact, str)


def test_empty_document_yields_empty_detail() -> None:
    assert extract_offer_detail("") == OfferDetail()


# RF-06: señales de confianza y tamaño fuera de las secciones de descripción
# y de contacto. HTML ficticio; las señales de la cabecera, de «Beneficios» y de
# «Acerca de la empresa» cuentan; las mismas palabras dentro de «Descripción»
# o de «Conoce al equipo de contratación» no.

DETAIL_SIGNALS_OUTSIDE = """<main>
  <section class="topcard">
    <h1>Ingeniera de datos</h1>
    <p>Empresa Ficticia S.L. · Sevilla, España</p>
    <p>Empresa verificada</p>
    <p>Fundada en 2015 · 51–200 empleados</p>
  </section>
  <h2>Descripción</h2>
  <p>Empresa verificada con 900 empleados, fundada en 1990.</p>
  <h2>Beneficios</h2>
  <p>Consultora de selección para proyectos de datos.</p>
  <h2>Conoce al equipo de contratación</h2>
  <p>Ana Ruiz · Agencia de selección</p>
  <h2>Acerca de la empresa</h2>
  <p>Republicada hace dos semanas.</p>
</main>"""


SENTINEL = "CENTINELA-FICTICIO-7731"

DETAIL_WITH_SENTINEL = f"""<main>
  <div class="ticket">
    <h1>Ingeniero de datos</h1>
    <p>Ejemplo Software S.L. · Valencia · {SENTINEL}</p>
  </div>
  <h2>Descripción</h2>
  <p>Modelado de datos y pipelines.</p>
  <h2>Beneficios</h2>
  <p>Horario flexible. {SENTINEL}</p>
  <h2>Conoce al equipo de contratación</h2>
  <p>Carmen Ficticia · Responsable de selección</p>
  <h2>Acerca de la empresa</h2>
  <p>Empresa verificada con 30 empleados. {SENTINEL}</p>
</main>"""


def test_only_derived_fields_are_kept() -> None:
    """RF-20: el detalle guarda solo los campos derivados y no el texto de la página.

    El centinela aparece fuera de las secciones de descripción y contacto. No
    debe quedar en ningún campo del resultado.
    """
    detail = extract_offer_detail(DETAIL_WITH_SENTINEL)

    assert set(OfferDetail.model_fields) == {
        "description",
        "hiring_contact",
        "company_trust_signals",
        "company_size",
    }
    assert set(detail.model_dump()) == set(OfferDetail.model_fields)
    assert detail.description == "Modelado de datos y pipelines."
    assert detail.company_size == (30, 30)
    assert detail.company_trust_signals == ("verified_page", "employee_count")

    for value in detail.model_dump().values():
        assert SENTINEL not in str(value)
    assert SENTINEL not in repr(detail)


def test_extracts_trust_signals_and_size_outside_description() -> None:
    detail = extract_offer_detail(DETAIL_SIGNALS_OUTSIDE)

    assert detail.company_trust_signals == (
        "verified_page",
        "employee_count",
        "company_age",
        "recruitment_agency_or_consultancy",
        "repost",
    )
    # El primer «N empleados» fuera de las secciones: 51–200, no el 900 de la
    # descripción.
    assert detail.company_size == (51, 200)
    # Las secciones de descripción y contacto siguen extrayendo su texto.
    assert (
        detail.description == "Empresa verificada con 900 empleados, fundada en 1990."
    )
    assert detail.hiring_contact == "Ana Ruiz · Agencia de selección"


@pytest.mark.parametrize(
    "block",
    [
        # Todas las señales y el tamaño, solo dentro de la descripción
        (
            "<h2>Descripción</h2>"
            "<p>Empresa verificada, 51–200 empleados, fundada en 2015, "
            "agencia de selección, republicada y consultora.</p>"
            "<h2>Beneficios</h2><p>Teletrabajo.</p>"
        ),
        # Las mismas señales, solo dentro del contacto de contratación
        (
            "<h2>Conoce al equipo de contratación</h2>"
            "<p>Empresa verificada, 51–200 empleados, fundada en 2015, "
            "agencia de selección, republicada y consultora.</p>"
            "<h2>Beneficios</h2><p>Teletrabajo.</p>"
        ),
    ],
)
def test_signals_inside_excluded_sections_are_ignored(block: str) -> None:
    detail = extract_offer_detail(block)

    assert detail.company_trust_signals == ()
    assert detail.company_size is None


def test_signal_outside_excluded_sections_counts_when_only_mention() -> None:
    # Un único mención fuera de las dos secciones basta para la señal.
    html = (
        "<h2>Descripción</h2><p>Desarrollar APIs.</p>"
        "<h2>Acerca de la empresa</h2><p>Empresa verificada.</p>"
    )
    detail = extract_offer_detail(html)

    assert detail.company_trust_signals == ("verified_page",)
    assert detail.company_size is None


# RF-06, palabras completas: «verificada» o «verified», sin distinguir
# mayúsculas, como palabra entera.


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Empresa VERIFICADA", ("verified_page",)),
        ("Company Verified by LinkedIn", ("verified_page",)),
        ("empresa verified", ("verified_page",)),
        ("Empresa verificadas", ()),
        ("Empresa no verificable", ()),
        ("Empresa reverificada", ()),
        ("Fundada en 2015", ("company_age",)),
        ("fundada en 2015", ("company_age",)),
        ("Fundada en el 2015", ()),
        ("Fundada en 20150", ()),
        ("Fundada en 201", ()),
        ("Republicada", ("repost",)),
        ("REPOSTED recently", ("repost",)),
        ("No republicada en otra plataforma", ("repost",)),
        ("Consultora de datos", ("recruitment_agency_or_consultancy",)),
        ("CONSULTORA", ("recruitment_agency_or_consultancy",)),
        ("consultoría de datos", ()),
        ("Agencia de selección técnica", ("recruitment_agency_or_consultancy",)),
        # `contains_term` ignora tildes en ambos lados, como en el resto del dominio.
        ("agencia de seleccion", ("recruitment_agency_or_consultancy",)),
    ],
)
def test_signal_keywords_match_whole_words_case_insensitive(
    text: str, expected: tuple[str, ...]
) -> None:
    html = f"<h2>Acerca de la empresa</h2><p>{text}</p>"

    assert extract_offer_detail(html).company_trust_signals == expected


def test_employee_count_requires_the_word_empleados_after_number() -> None:
    assert extract_offer_detail("<p>250 empleados</p>").company_trust_signals == (
        "employee_count",
    )
    assert extract_offer_detail("<p>250 personas</p>").company_trust_signals == ()
    assert extract_offer_detail("<p>250 empleadosx</p>").company_trust_signals == ()
    assert extract_offer_detail("<p>empleados 250</p>").company_trust_signals == ()


# RF-06, regla de rangos: «A–B empleados» da (A, B); un número N da (N, N).


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("11–50 empleados", (11, 50)),
        ("11-50 empleados", (11, 50)),
        ("11 - 50 empleados", (11, 50)),
        ("1.000–5.000 empleados", (1000, 5000)),
        ("1,000 - 5,000 empleados", (1000, 5000)),
        ("250 empleados", (250, 250)),
        ("1.200 empleados", (1200, 1200)),
        ("Más de 500 empleados", (500, 500)),
    ],
)
def test_size_range_and_single_number(text: str, expected: tuple[int, int]) -> None:
    html = f"<h2>Acerca de la empresa</h2><p>{text}</p>"
    detail = extract_offer_detail(html)

    assert detail.company_size == expected
    assert detail.company_trust_signals == ("employee_count",)


def test_size_takes_first_employee_mention_outside_sections() -> None:
    html = (
        "<p>11–50 empleados</p>"
        "<h2>Beneficios</h2><p>Hasta 500 empleados en el grupo.</p>"
    )

    assert extract_offer_detail(html).company_size == (11, 50)


# CB-09: sin señales ni tamaño en el HTML → lista vacía y tamaño nulo, sin error.


@pytest.mark.parametrize(
    "html",
    [
        "",
        "   ",
        "<html><body><p>Sin señales en esta página.</p></body></html>",
        # HTML de detalle ficticio sin señales ni tamaño
        DETAIL_NO_TEAM,
    ],
)
def test_no_signals_gives_empty_list_and_null_size(html: str) -> None:
    detail = extract_offer_detail(html)

    assert detail.company_trust_signals == ()
    assert detail.company_size is None


def test_empty_detail_defaults_for_signals_and_size() -> None:
    detail = OfferDetail()

    assert detail.company_trust_signals == ()
    assert detail.company_size is None

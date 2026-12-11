"""Pruebas de `LinkedInJobSearch` con dobles de página y HTML en fixture.

Sin red ni LinkedIn real; `HumanPacer` con semilla + `sleep` fake; `RunBrake`
con `RunBlocker`/`RunLogWriter` dobles en memoria y reloj falso; señales de
riesgo simuladas. Escenarios 7, 8, 14-16, 18-24 de la spec (TASK-05), con los
tests de `collect_offers` adaptados a la semántica nueva (TASK-04): pre-filtro
con `exclude_offer`, deduplicación con `seen_ids`, apertura real del detalle
contada con `record_offer_opened` y segundo filtro. Tests de apertura de
ofertas (TASK-07): escenarios 1, 2, 5-7 y 9 y casos CB-02 a CB-05 con los
fixtures `linkedin_job_detail.html` y `linkedin_job_detail_no_team.html`.
Solo lectura: nada escrito en la página, sin `click`, sin login, sin
perfiles; el detalle de la oferta se
abre de solo lectura; límites duros 3/30/3; `fit_threshold` no transportado;
URL registrada sin consulta ni fragmento; nada persistido salvo el freno.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import random
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from job_helper.application.browser_session import BrowserSession
from job_helper.application.run_brake import (
    RiskDetectedError,
    RunBlockedError,
    RunBrake,
    build_run_brake,
)
from job_helper.application.run_log_writer import RunLogEntry
from job_helper.domain.criteria import (
    CompanySize,
    Criteria,
    Exclusions,
    Limits,
    Preferences,
    Rubric,
    Rules,
    SalaryPreference,
    Search,
)
from job_helper.domain.deduplication import deduplicate_offers
from job_helper.domain.human_pacer import (
    between_steps_delay,
    reading_delay,
    startup_delay,
)
from job_helper.domain.job_offer import JobOffer
from job_helper.domain.modality import Modality
from job_helper.domain.risk_signal import RiskOrigin, RiskSignal, detect_risk
from job_helper.domain.search_url import LINKEDIN_JOBS_SEARCH_URL, SearchSteps
from job_helper.domain.seniority import Seniority
from job_helper.domain.volume_budget import (
    HARD_MAX_OFFERS_OPENED,
    HARD_MAX_PROFILES_VISITED,
    HARD_MAX_SEARCHES,
    VolumeBudget,
    volume_budget,
)
from job_helper.infrastructure.browser.chrome_session import ChromeSession
from job_helper.infrastructure.browser.linkedin_jobs import (
    LinkedInJobSearch,
    LinkedInSearchError,
)
from job_helper.infrastructure.browser.sleep import sleep
from job_helper.shared.errors import DomainError, Kind

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

_NOW = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
_SEED = 2026
_SCROLL_STEPS = 3
_SCROLL_PIXELS = 800
_SEARCH_URL = "https://www.linkedin.com/jobs/search/?keywords=backend"
_TITLE = "Empleos de backend | LinkedIn"

# Textos visibles que extrae la regla de dominio de los fixtures nuevos.
_DETAIL_DESCRIPTION = (
    "Construir tuberías de datos en Python y orquestar flujos con Airflow. "
    "Python SQL Requiere asistencia presencial a la oficina dos días por "
    "semana."
)
_DETAIL_CONTACT = "Nuria Vega · Responsable de selección Iván Cordero · Talento técnico"
_NO_TEAM_DESCRIPTION = "Analizar métricas de producto en SQL y Python."

# Métodos de Playwright que nunca deben usarse: nada escrito, sin acciones ni
# login, sin perfiles; el detalle de la oferta solo se navega y se lee.
_FORBIDDEN_PAGE_CALLS = frozenset(
    {
        "fill",
        "type",
        "press",
        "press_sequentially",
        "click",
        "dblclick",
        "check",
        "uncheck",
        "select_option",
        "set_input_files",
        "tap",
        "hover",
        "drag_to",
        "dispatch_event",
        "focus",
        "blur",
        "keyboard",
        "set_content",
        "insert_text",
        "screenshot",
        "pdf",
        "expect_navigation",
        "wait_for_timeout",
    }
)

Event = tuple[Any, ...]


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _limits(**overrides: int) -> Limits:
    base: dict[str, int] = {
        "max_searches": HARD_MAX_SEARCHES,
        "max_offers_opened": HARD_MAX_OFFERS_OPENED,
        "max_profiles_visited": HARD_MAX_PROFILES_VISITED,
        "fit_threshold": 70,
    }
    base.update(overrides)
    return Limits(**base)


def _budget(**overrides: int) -> VolumeBudget:
    base: dict[str, int] = {
        "searches": 0,
        "offers_opened": 0,
        "profiles_visited": 0,
        "max_searches": HARD_MAX_SEARCHES,
        "max_offers_opened": HARD_MAX_OFFERS_OPENED,
        "max_profiles_visited": HARD_MAX_PROFILES_VISITED,
    }
    base.update(overrides)
    return VolumeBudget(**base)


def _many_cards_html(count: int, *, start: int = 1000) -> str:
    items = "".join(
        f'<li><a href="/jobs/view/{start + index}">Oferta {index}</a>'
        f"<span>Empresa {index}</span><span>Madrid</span></li>"
        for index in range(count)
    )
    return f"<ul>{items}</ul>"


def _cards_html(cards: tuple[tuple[str, str, str], ...]) -> str:
    """Página de búsqueda ficticia: (id, título, empresa) por tarjeta."""
    items = "".join(
        f'<li><a href="/jobs/view/{linkedin_id}">{title}</a>'
        f"<span>{company}</span><span>Madrid</span></li>"
        for linkedin_id, title, company in cards
    )
    return f"<ul>{items}</ul>"


def _view_url(linkedin_id: str) -> str:
    return f"https://www.linkedin.com/jobs/view/{linkedin_id}"


class MouseDouble:
    """Doble de `page.mouse`; la rueda genera eventos reales del navegador."""

    def __init__(self, page: "PageDouble") -> None:
        self._page = page

    def wheel(self, delta_x: int, delta_y: int) -> None:
        self._page.wheel_calls.append((delta_x, delta_y))
        self._page.events.append(("wheel", delta_x, delta_y))


class ElementDouble:
    """Doble del elemento `<iframe>` de un frame: solo expone la visibilidad."""

    def __init__(self, *, visible: bool = True, error: bool = False) -> None:
        self._visible = visible
        self._error = error

    def is_visible(self, **_: Any) -> bool:
        if self._error:
            raise RuntimeError("visibilidad no comprobable")
        return self._visible


class FrameDouble:
    """Doble de Playwright `Frame`: URL y elemento `<iframe>` que lee el adaptador.

    `visible=False` simula un iframe oculto; `visibility_error=True` simula que
    la visibilidad no se puede leer (fail-closed, RNF-02).
    """

    def __init__(
        self,
        url: str,
        *,
        visible: bool = True,
        visibility_error: bool = False,
    ) -> None:
        self.url = url
        self._element = ElementDouble(visible=visible, error=visibility_error)

    def frame_element(self) -> ElementDouble:
        return self._element


class MainFrameDouble:
    """Frame principal de la página: su URL es la de la página en cada momento."""

    def __init__(self, page: "PageDouble") -> None:
        self._page = page

    @property
    def url(self) -> str:
        return self._page.url


_RESULTS_URL = "https://www.linkedin.com/jobs/search-results/"
_ESPANA_HREF = f"{_RESULTS_URL}?geoId=105646813"
_UPDATING_TEXT = "Actualizando tu búsqueda…"
_STABILITY_SLEEP = 1.0
_QUERY_BOX_MARK = "typeahead-input"


def _step(
    query: str = "backend",
    *,
    location: str | None = None,
    posted_within: str = "",
) -> SearchSteps:
    return SearchSteps(query=query, location=location, posted_within=posted_within)


_STEP = _step()


def _typed(page: "PageDouble") -> list[str]:
    """Consultas escritas en la caja de búsqueda, en orden."""
    return [
        str(call[2])
        for call in page.ui_calls
        if call[0] == "fill" and _QUERY_BOX_MARK in str(call[1])
    ]


def _clicks(page: "PageDouble") -> list[str]:
    return [str(call[1]) for call in page.ui_calls if call[0] == "click"]


class LocatorDouble:
    """Doble de Playwright `Locator`: registra la acción y su selector."""

    def __init__(self, page: "PageDouble", selector: str) -> None:
        self._page = page
        self._selector = selector

    @property
    def first(self) -> "LocatorDouble":
        return self

    def _act(self, action: str, *args: Any) -> None:
        self._page.ui_calls.append((action, self._selector, *args))
        self._page.events.append(("ui", action, self._selector))

    def fill(self, value: str, **_: Any) -> None:
        self._act("fill", value)

    def press(self, key: str, **_: Any) -> None:
        self._act("press", key)
        if key == "Enter" and self._page.after_search is not None:
            self._page.content_value = self._page.after_search

    def click(self, **_: Any) -> None:
        self._act("click")

    def wait_for(self, state: str | None = None, **_: Any) -> None:
        self._act("wait_for", state)
        if (
            self._page.updating_forever
            and state == "hidden"
            and (_UPDATING_TEXT in self._selector)
        ):
            raise TimeoutError("el aviso de actualización no desapareció")

    def get_attribute(self, name: str, **_: Any) -> str | None:
        self._act("get_attribute", name)
        return self._page.option_href if name == "href" else None

    def count(self) -> int:
        self._act("count")
        return 1

    def inner_text(self, **_: Any) -> str:
        self._act("inner_text")
        reads = self._page.counter_reads
        return reads.pop(0) if len(reads) > 1 else reads[0]

    def get_by_role(self, role: str, *, name: str, **_: Any) -> "LocatorDouble":
        return LocatorDouble(self._page, f"{self._selector} >> role={role}[{name}]")

    def get_by_text(self, text: str, **_: Any) -> "LocatorDouble":
        return LocatorDouble(self._page, f"{self._selector} >> text={text}")


class PageDouble:
    """Doble de Playwright `Page`; sin red; método no permitido se registra.

    `landing` fija la URL que deja cada `goto` (`None` usa la redirección o la
    URL pedida). `after_search` es el HTML que aparece al pulsar Enter en la
    caja de búsqueda. `counter_reads` son las lecturas del contador; la última
    se repite. `updating_forever` simula el aviso de actualización sin fin.
    """

    def __init__(
        self,
        *,
        url: str = _SEARCH_URL,
        title: str = _TITLE,
        content: str = "",
        contents: dict[str, str] | None = None,
        redirects: dict[str, str] | None = None,
        landing: Iterable[str | None] = (),
        events: list[Event] | None = None,
        frame_urls: tuple[str, ...] = (),
        after_search: str | None = None,
        counter_reads: tuple[str, ...] = ("25 resultados",),
        option_href: str = _ESPANA_HREF,
        updating_forever: bool = False,
    ) -> None:
        self.unknown_calls: list[str] = []
        self.url = url
        self.title_value = title
        self.content_value = content
        self._contents = contents or {}
        self._redirects = redirects or {}
        self._landing = list(landing)
        self.events = events if events is not None else []
        self.goto_calls: list[tuple[str, str | None]] = []
        self.wait_for_load_state_calls: list[str | None] = []
        self.wheel_calls: list[tuple[int, int]] = []
        self.mouse = MouseDouble(self)
        self.frames: list[FrameDouble] = [FrameDouble(frame) for frame in frame_urls]
        self.main_frame = MainFrameDouble(self)
        self.content_calls = 0
        self.title_calls = 0
        self.ui_calls: list[tuple[Any, ...]] = []
        self.after_search = after_search
        self.counter_reads = list(counter_reads)
        self.option_href = option_href
        self.updating_forever = updating_forever

    def goto(self, url: str, *, wait_until: str | None = None, **_: Any) -> None:
        self.goto_calls.append((url, wait_until))
        self.events.append(("goto", url))
        landed = self._landing.pop(0) if self._landing else None
        self.url = landed or self._redirects.get(url, url)

    def wait_for_load_state(self, state: str | None = None, *_: Any, **__: Any) -> None:
        self.wait_for_load_state_calls.append(state)
        self.events.append(("wait_for_load_state", state))

    def wait_for_url(self, url: str, **_: Any) -> None:
        self.ui_calls.append(("wait_for_url", url))
        self.events.append(("ui", "wait_for_url", url))
        self.url = _RESULTS_URL

    def locator(self, selector: str, **_: Any) -> LocatorDouble:
        return LocatorDouble(self, selector)

    def get_by_text(self, text: str, **_: Any) -> LocatorDouble:
        return LocatorDouble(self, f"text={text}")

    def title(self) -> str:
        self.title_calls += 1
        self.events.append(("title", self.title_value))
        return self.title_value

    def content(self) -> str:
        self.content_calls += 1
        self.events.append(("content", self.content_calls))
        return self._contents.get(self.url, self.content_value)

    def __getattr__(self, name: str) -> Callable[..., None]:
        def _record(*_: Any, **__: Any) -> None:
            self.unknown_calls.append(name)
            self.events.append(("unknown", name))

        return _record


class BrakeDouble:
    """Doble de `RunBrake`; registra `observe`; orden compartido con la página.

    Recibe la URL, el título y los frames visibles de desafío, sin contenido.
    """

    def __init__(
        self,
        *,
        events: list[Event] | None = None,
        risky: Callable[[str, str], bool] | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.observe_calls: list[tuple[str, str]] = []
        self.frame_urls_calls: list[tuple[str, ...]] = []
        self.events = events if events is not None else []
        self._risky = risky
        self._error = error
        self.notices: list[str] = []

    def notice(self, code: str) -> None:
        self.notices.append(code)
        self.events.append(("notice", code))

    def observe(
        self,
        *,
        url: str,
        title: str,
        visible_frame_urls: Iterable[str] = (),
    ) -> None:
        self.observe_calls.append((url, title))
        self.frame_urls_calls.append(tuple(visible_frame_urls))
        self.events.append(("observe", url, title))
        if self._error is not None:
            raise self._error
        if self._risky is not None and self._risky(url, title):
            raise RiskDetectedError(RiskSignal.CAPTCHA)


class FakeSleeper:
    """`sleep` fake; registra duraciones; no duerme de verdad."""

    def __init__(self) -> None:
        self.durations: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.durations.append(seconds)


class FakeRunBlocker:
    def __init__(self, *, blocked: bool = False) -> None:
        self.is_blocked = blocked
        self.blocked_calls = 0
        self.block_calls: list[tuple[str, datetime]] = []

    def blocked(self) -> bool:
        self.blocked_calls += 1
        return self.is_blocked

    def block(self, *, signal: str, when: datetime) -> None:
        self.block_calls.append((signal, when))
        self.is_blocked = True


class FakeRunLogWriter:
    def __init__(self) -> None:
        self.entries: list[RunLogEntry] = []

    def write(self, entry: RunLogEntry) -> None:
        self.entries.append(entry)


class FakeClock:
    def __init__(self, moment: datetime = _NOW) -> None:
        self.moment = moment
        self.calls = 0

    def __call__(self) -> datetime:
        self.calls += 1
        return self.moment


def _real_brake(
    *, blocked: bool = False
) -> tuple[RunBrake, FakeRunBlocker, FakeRunLogWriter]:
    blocker = FakeRunBlocker(blocked=blocked)
    writer = FakeRunLogWriter()
    brake = build_run_brake(blocker, writer, clock=FakeClock())
    brake.start(limits=_limits())
    return brake, blocker, writer


def _search(
    page: PageDouble, *, sleeper: FakeSleeper, **kwargs: Any
) -> LinkedInJobSearch:
    params: dict[str, Any] = {
        "sleeper": sleeper,
        "scroll_steps": _SCROLL_STEPS,
        "scroll_pixels": _SCROLL_PIXELS,
    }
    params.update(kwargs)
    return LinkedInJobSearch(page, **params)


def _criteria_excluding(**terms: tuple[str, ...]) -> Criteria:
    """`_criteria()` con campos de `Exclusions` sustituidos para el test."""
    criteria = _criteria()
    exclusions = criteria.exclusions.model_copy(update=terms)
    return criteria.model_copy(update={"exclusions": exclusions})


def _card(linkedin_id: str, *, title: str, company: str) -> JobOffer:
    return JobOffer(
        linkedin_id=linkedin_id,
        title=title,
        company=company,
        modality=Modality.UNKNOWN,
        url=_view_url(linkedin_id),
    )


class DetailBlockingBrake(BrakeDouble):
    """Freno doble que bloquea solo al observar una página de detalle."""

    def __init__(self, *, message: str, events: list[Event] | None = None) -> None:
        super().__init__(events=events)
        self.message = message

    def observe(
        self,
        *,
        url: str,
        title: str,
        visible_frame_urls: Iterable[str] = (),
    ) -> None:
        if "/jobs/view/" in url:
            raise RunBlockedError(self.message)
        super().observe(url=url, title=title, visible_frame_urls=visible_frame_urls)


class DetailFailingPage(PageDouble):
    """Página cuyo fallo técnico ocurre solo en el detalle: `goto` o `content`."""

    def __init__(self, *, failing: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.failing = failing

    def goto(self, url: str, *, wait_until: str | None = None, **_: Any) -> None:
        if self.failing == "goto" and "/jobs/view/" in url:
            raise TimeoutError("no se llegó a abrir la página de detalle")
        super().goto(url, wait_until=wait_until)

    def content(self) -> str:
        if self.failing == "content" and "/jobs/view/" in self.url:
            raise RuntimeError("falló la lectura del detalle")
        return super().content()


# Escenario 7: por cada búsqueda abrir y scroll (RF-08, RF-09, RF-10)


def test_collect_cards_goto_wait_and_scroll() -> None:
    page = PageDouble(content=_fixture("linkedin_jobs_page.html"), url=_SEARCH_URL)
    sleeper = FakeSleeper()
    brake = BrakeDouble()
    search = _search(page, sleeper=sleeper)

    offers = search.collect_cards(_STEP, brake=brake)

    # Navega a la página base sin parámetros; la consulta se escribe en la caja.
    assert page.goto_calls == [(LINKEDIN_JOBS_SEARCH_URL, "domcontentloaded")]
    assert page.wait_for_load_state_calls == [
        "domcontentloaded",
        "domcontentloaded",
        "domcontentloaded",
    ]
    assert page.title_calls == 3
    # Freno tras la carga, tras la búsqueda y tras el scroll; con la URL real.
    assert brake.observe_calls == [
        (LINKEDIN_JOBS_SEARCH_URL, _TITLE),
        (_RESULTS_URL, _TITLE),
        (_RESULTS_URL, _TITLE),
    ]
    # Scroll con la rueda del ratón: eventos reales, sin JavaScript inyectado.
    assert page.wheel_calls == [(0, _SCROLL_PIXELS)] * _SCROLL_STEPS
    # `page.content()` para extraer; no se silencia nada.
    assert page.content_calls >= 1
    assert page.unknown_calls == []
    # Pausas humanas: startup + espera de estabilización (dos) + entre pasos +
    # lectura; `sleep` fake.
    assert len(sleeper.durations) == _SCROLL_STEPS + 4
    # Tarjetas mínimas; sin CSS de LinkedIn; orden documento; sin repetidos.
    assert len(offers) == 3
    assert [offer.linkedin_id for offer in offers] == [
        "4100000001",
        "4100000002",
        "4100000003",
    ]
    assert all(offer.modality is Modality.UNKNOWN for offer in offers)
    assert offers[0].url == "https://www.linkedin.com/jobs/view/4100000001"
    assert all(offer.description is None for offer in offers)
    assert all(offer.salary is None for offer in offers)
    assert all(offer.seniority is None for offer in offers)
    assert all(offer.contract_type is None for offer in offers)
    assert all(offer.sector is None for offer in offers)


def test_collect_cards_goto_wait_before_scroll_and_observe_before_extract() -> None:
    events: list[Event] = []
    page = PageDouble(
        content=_fixture("linkedin_jobs_page_no_css.html"),
        url=_SEARCH_URL,
        events=events,
    )
    brake = BrakeDouble(events=events)
    _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    kinds = [event[0] for event in events]
    # `goto` + espera de carga antes de `observe`.
    assert kinds.index("goto") < kinds.index("wait_for_load_state")
    assert kinds.index("wait_for_load_state") < kinds.index("observe")
    # El freno mira URL, título y frames visibles; no lee el HTML (RF-08).
    assert "content" not in kinds[: kinds.index("observe")]
    # El HTML para extraer se lee después de la búsqueda, no antes del freno.
    assert kinds.index("observe") < kinds.index("content")
    # Freno antes del scroll con la rueda.
    assert kinds.index("observe") < kinds.index("wheel")
    # `wait_until="domcontentloaded"`, no `networkidle`; tras la búsqueda también.
    assert page.wait_for_load_state_calls == [
        "domcontentloaded",
        "domcontentloaded",
        "domcontentloaded",
    ]
    assert page.goto_calls[0][1] == "domcontentloaded"


# Escenario 8: scroll con `HumanPacer` determinista + `sleep` fake (RF-09)


def test_scroll_human_pacer_deterministic_fake_sleep() -> None:
    content = _fixture("linkedin_jobs_page.html")
    steps = _SCROLL_STEPS

    def _run(seed: int) -> tuple[list[float], PageDouble]:
        random.seed(seed)
        sleeper = FakeSleeper()
        page = PageDouble(content=content, url=_SEARCH_URL)
        _search(page, sleeper=sleeper, scroll_steps=steps).collect_cards(
            _STEP, brake=BrakeDouble()
        )
        return sleeper.durations, page

    first, first_page = _run(_SEED)
    second, _ = _run(_SEED)

    # Misma semilla → mismo orden y duraciones; no se duerme de verdad.
    assert first == second
    # startup + 2 estabilización + N entre pasos + lectura
    assert len(first) == steps + 4
    # Scroll en N pasos con la rueda; nada escrito en la página.
    assert first_page.wheel_calls == [(0, _SCROLL_PIXELS)] * steps
    assert first_page.unknown_calls == []

    # Duraciones de `startup_delay`, espera de estabilización, `between_steps_delay`
    # y `reading_delay`, en orden fijo.
    random.seed(_SEED)
    expected_startup = startup_delay()
    expected_between = [between_steps_delay() for _ in range(steps)]
    expected_reading = reading_delay(content)
    assert first == [
        expected_startup,
        _STABILITY_SLEEP,
        _STABILITY_SLEEP,
        *expected_between,
        expected_reading,
    ]
    assert first[0] == expected_startup
    assert first[3 : 3 + steps] == expected_between
    assert first[-1] == expected_reading


def test_scroll_steps_and_pixels_configurable_and_no_real_sleep() -> None:
    page = PageDouble(content="", url=_SEARCH_URL)
    sleeper = FakeSleeper()
    _search(page, sleeper=sleeper, scroll_steps=1, scroll_pixels=123).collect_cards(
        _STEP, brake=BrakeDouble()
    )
    assert page.wheel_calls == [(0, 123)]
    # startup + 2 estabilización + 1 paso + lectura + 2 de la espera del aviso
    # `zero_cards`, porque el HTML no trae tarjetas.
    assert len(sleeper.durations) == 7


def test_sleep_default_is_infrastructure_sleep_and_injectable() -> None:
    assert callable(sleep)
    params = inspect.signature(LinkedInJobSearch.__init__).parameters
    assert params["sleeper"].default is sleep
    assert params["scroll_steps"].default == 3
    assert params["scroll_pixels"].default == 800
    assert params["wait_until"].default == "domcontentloaded"
    assert params["timeout_ms"].default == 20_000


# Escenario 14: página sin resultados (RF-14, CB-01, CB-22, CB-26)


def test_collect_cards_empty_page() -> None:
    page = PageDouble(content=_fixture("linkedin_jobs_empty.html"), url=_SEARCH_URL)
    result = _search(page, sleeper=FakeSleeper()).collect_cards(
        _STEP, brake=BrakeDouble()
    )
    assert result == ()
    assert page.content_calls >= 1  # `page.content()` igualmente
    # Página sin scroll posible / contenido vacío → tupla vacía; no error.


def test_collect_cards_empty_string_content() -> None:
    page = PageDouble(content="", url=_SEARCH_URL)
    result = _search(page, sleeper=FakeSleeper()).collect_cards(
        _STEP, brake=BrakeDouble()
    )
    assert result == ()


def test_collect_cards_reads_page_html_once() -> None:
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Datos Dos"),
    )
    page = PageDouble(content=_cards_html(cards), url=_SEARCH_URL)

    offers = _search(page, sleeper=FakeSleeper()).collect_cards(
        _STEP, brake=BrakeDouble()
    )

    # La extracción une tarjetas previas y posteriores al desplazamiento.
    assert page.content_calls == 2
    assert [offer.linkedin_id for offer in offers] == [
        "4100000001",
        "4100000002",
    ]


def test_collect_cards_uses_cards_loaded_after_scroll() -> None:
    cards = (("4100000009", "Desarrollador PHP", "Empresa Prueba"),)

    class LazyPage(PageDouble):
        def content(self) -> str:
            self.content_value = _cards_html(cards) if self.wheel_calls else ""
            return super().content()

    page = LazyPage(url=_SEARCH_URL)

    offers = _search(page, sleeper=FakeSleeper()).collect_cards(
        _STEP, brake=BrakeDouble()
    )

    assert [offer.linkedin_id for offer in offers] == ["4100000009"]


def test_collect_offers_empty_page_advances_no_offers() -> None:
    page = PageDouble(content=_fixture("linkedin_jobs_empty.html"), url=_SEARCH_URL)
    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(max_searches=1, max_offers_opened=10),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert offers == ()
    assert result.offers_opened == 0  # no `record_offer_opened`
    assert result.searches == 1  # `record_search` por página abierta
    assert result.profiles_visited == 0


# Escenario 15: `VolumeBudget` respetado (RF-15, RF-17, CB-14, CB-15)


def test_collect_offers_respects_volume_budget() -> None:
    steps = [_step("a"), _step("b"), _step("c")]
    page = PageDouble(content=_many_cards_html(50), url=_SEARCH_URL)
    search = _search(page, sleeper=FakeSleeper())
    budget = _budget(max_searches=2, max_offers_opened=5, max_profiles_visited=3)

    offers, result = search.collect_offers(
        steps,
        brake=BrakeDouble(),
        budget=budget,
        criteria=_criteria(),
        seen_ids=frozenset(),
    )

    # No más de `max_searches` búsquedas: se escriben las dos primeras consultas.
    assert _typed(page) == ["a", "b"]
    search_gotos = [u for u, _ in page.goto_calls if "/jobs/view/" not in u]
    assert search_gotos == [LINKEDIN_JOBS_SEARCH_URL] * 2
    assert result.searches == 2
    # Total ofertas ≤ `max_offers_opened`; `record_offer_opened` por apertura real.
    assert len(offers) == 5
    assert result.offers_opened == 5
    # Cada emitida corresponde a un `/jobs/view/` efectivamente abierto.
    assert len([u for u, _ in page.goto_calls if "/jobs/view/" in u]) == 5
    # `record_profile_visited` no se llama.
    assert result.profiles_visited == 0
    # `search_limit_reached`/`offer_limit_reached` paran; sin exceder.
    assert result.search_limit_reached()
    assert result.offer_limit_reached()
    assert not result.profile_limit_reached()
    # `deduplicate_offers`; orden documento.
    assert len({offer.linkedin_id for offer in offers}) == len(offers)


def test_collect_offers_reports_completed_searches_and_openings() -> None:
    updates: list[tuple[str, int, int]] = []
    page = PageDouble(content=_many_cards_html(5), url=_SEARCH_URL)
    search = _search(
        page, sleeper=FakeSleeper(), progress=lambda *event: updates.append(event)
    )

    search.collect_offers(
        [_step("a"), _step("b")],
        brake=BrakeDouble(),
        budget=_budget(max_searches=2, max_offers_opened=3),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )

    assert updates == [
        ("Búsquedas", 0, 2),
        ("Búsquedas", 1, 2),
        ("Búsquedas", 2, 2),
        ("Ofertas abiertas", 0, 3),
        ("Ofertas abiertas", 1, 3),
        ("Ofertas abiertas", 2, 3),
        ("Ofertas abiertas", 3, 3),
    ]


def test_collect_offers_publishes_each_opened_offer() -> None:
    opened: list[tuple[str | None, int]] = []
    page = PageDouble(content=_many_cards_html(5), url=_SEARCH_URL)

    _search(page, sleeper=FakeSleeper()).collect_offers(
        [_step("a")],
        brake=BrakeDouble(),
        budget=_budget(max_searches=1, max_offers_opened=3),
        criteria=_criteria(),
        seen_ids=frozenset(),
        on_opened=lambda offer, count: opened.append(
            (offer.linkedin_id if offer else None, count)
        ),
    )

    assert [count for _, count in opened] == [1, 2, 3]
    assert all(linkedin_id is not None for linkedin_id, _ in opened)


def test_collect_offers_deduplicates_across_pages() -> None:
    html = '<ul><li><a href="/jobs/view/77">X</a><span>C</span></li></ul>'
    page = PageDouble(content=html, url=_SEARCH_URL)
    offers, _ = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_step("a"), _step("b")],
        brake=BrakeDouble(),
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert len(offers) == 1
    assert offers[0].linkedin_id == "77"


def test_collect_offers_max_offers_zero_emits_nothing() -> None:
    page = PageDouble(content=_many_cards_html(5), url=_SEARCH_URL)
    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(max_offers_opened=0),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert offers == ()
    assert result.offers_opened == 0
    # No error; página de búsqueda abierta pero ningún detalle abierto.
    assert result.searches == 1
    assert all("/jobs/view/" not in u for u, _ in page.goto_calls)


def test_collect_offers_max_searches_zero_opens_nothing() -> None:
    page = PageDouble(content=_many_cards_html(5), url=_SEARCH_URL)
    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP, _STEP],
        brake=BrakeDouble(),
        budget=_budget(max_searches=0),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert offers == ()
    assert page.goto_calls == []  # no se abre nada
    assert result.searches == 0
    assert result.offers_opened == 0


def test_collect_offers_offers_opened_capped_below_card_count() -> None:
    page = PageDouble(content=_many_cards_html(10), url=_SEARCH_URL)
    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(max_offers_opened=3),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert len(offers) == 3
    assert result.offers_opened == 3
    assert result.offer_limit_reached()


def test_collect_offers_search_limit_reached_at_start() -> None:
    page = PageDouble(content=_many_cards_html(5), url=_SEARCH_URL)
    already = _budget(searches=3, max_searches=3)
    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=already,
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert offers == ()
    assert page.goto_calls == []  # `search_limit_reached` al empezar (3 alcanzado)
    assert result.searches == 3


# Escenario 16: límites duros 3/30/3 (RF-16, RF-18, CB-13, CB-17, CB-18)


def test_collect_offers_hard_limits_3_30_3() -> None:
    urls = [_step(f"rol {i}") for i in range(20)]
    page = PageDouble(content=_many_cards_html(100), url=_SEARCH_URL)
    # `VolumeBudget` construido a mano con máximos por encima de los duros.
    hand_built = _budget(
        max_searches=999, max_offers_opened=999, max_profiles_visited=999
    )

    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        urls,
        brake=BrakeDouble(),
        budget=hand_built,
        criteria=_criteria(),
        seen_ids=frozenset(),
    )

    search_gotos = [u for u, _ in page.goto_calls if "/jobs/search" in u]
    detail_gotos = [u for u, _ in page.goto_calls if "/jobs/view/" in u]
    assert len(search_gotos) == HARD_MAX_SEARCHES == 3
    assert result.searches == 3
    assert len(offers) == HARD_MAX_OFFERS_OPENED == 30
    assert len(detail_gotos) == HARD_MAX_OFFERS_OPENED == 30
    assert result.offers_opened == 30
    assert result.max_searches == 3
    assert result.max_offers_opened == 30
    assert result.max_profiles_visited == HARD_MAX_PROFILES_VISITED == 3
    assert result.profiles_visited == 0  # no se visitan perfiles
    assert not result.profile_limit_reached()  # 0 < 3; no se toca el máximo
    # `fit_threshold` no transportado.
    assert not hasattr(result, "fit_threshold")


def test_collect_offers_negative_limits_clamped_to_zero() -> None:
    page = PageDouble(content=_many_cards_html(5), url=_SEARCH_URL)
    negative = _budget(max_searches=-5, max_offers_opened=-5, max_profiles_visited=-5)
    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=negative,
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert offers == ()
    assert page.goto_calls == []
    assert result.max_searches == 0
    assert result.max_offers_opened == 0
    assert result.max_profiles_visited == 0


def test_collect_offers_reclamps_hand_built_budget() -> None:
    page = PageDouble(content=_many_cards_html(5), url=_SEARCH_URL)
    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(max_offers_opened=10_000, max_searches=10_000),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert result.max_offers_opened == 30
    assert result.max_searches == 3
    assert len(offers) == 5


def test_collect_offers_uses_volume_budget_and_hard_constants() -> None:
    budget = volume_budget(
        _limits(max_searches=100, max_offers_opened=100, max_profiles_visited=100)
    )
    assert budget.max_searches == HARD_MAX_SEARCHES == 3
    assert budget.max_offers_opened == HARD_MAX_OFFERS_OPENED == 30
    assert budget.max_profiles_visited == HARD_MAX_PROFILES_VISITED == 3
    assert not hasattr(budget, "fit_threshold")  # `fit_threshold` no transportado


# Escenario 18: freno `CAPTCHA` (RF-19, RF-20, CB-19, CB-20)


def test_brake_captcha_stops() -> None:
    checkpoint = "https://www.linkedin.com/checkpoint/challenge"
    page = PageDouble(
        content=_fixture("linkedin_jobs_page.html"),
        landing=(checkpoint,),
        title="LinkedIn",
    )
    sleeper = FakeSleeper()
    brake, blocker, writer = _real_brake()

    with pytest.raises(RiskDetectedError) as exc_info:
        _search(page, sleeper=sleeper).collect_cards(_STEP, brake=brake)

    assert exc_info.value.signal is RiskSignal.CAPTCHA
    detection = detect_risk(url=checkpoint, title="LinkedIn")
    assert detection is not None
    assert detection.signal is RiskSignal.CAPTCHA
    assert detection.origin is RiskOrigin.URL
    # Bloqueo persistente + log `stopped_by_risk` con la señal; no se sigue.
    assert blocker.block_calls == [(RiskSignal.CAPTCHA.value, _NOW)]
    assert blocker.is_blocked
    assert len(writer.entries) == 1
    assert writer.entries[0].result == "stopped_by_risk"
    assert writer.entries[0].signal is RiskSignal.CAPTCHA
    assert page.wheel_calls == []  # no scroll tras el freno
    assert sleeper.durations == []  # no `startup_delay` tras el freno
    assert page.content_calls == 0  # el freno no necesita el HTML
    assert checkpoint not in str(exc_info.value)  # sin datos sensibles


@pytest.mark.parametrize("marker", ["/checkpoint", "captcha", "checkpoint"])
def test_brake_captcha_stops_markers(marker: str) -> None:
    if marker.startswith("/"):
        url = f"https://www.linkedin.com{marker}/challenge"
        title = "LinkedIn"
    else:
        url = "https://www.linkedin.com/jobs/search/"
        title = marker
    page = PageDouble(content="", landing=(url,), title=title)
    brake, blocker, _ = _real_brake()
    with pytest.raises(RiskDetectedError) as exc_info:
        _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)
    assert exc_info.value.signal is RiskSignal.CAPTCHA
    assert blocker.is_blocked


# Escenario 19: freno actividad inusual (RF-20)


@pytest.mark.parametrize(
    "title", ["Unusual activity", "restricted", "Suspicious activity"]
)
def test_brake_unusual_activity_stops(title: str) -> None:
    page = PageDouble(content="", landing=(_SEARCH_URL,), title=title)
    sleeper = FakeSleeper()
    brake, blocker, writer = _real_brake()

    with pytest.raises(RiskDetectedError) as exc_info:
        _search(page, sleeper=sleeper).collect_cards(_STEP, brake=brake)

    assert exc_info.value.signal is RiskSignal.UNUSUAL_ACTIVITY
    assert blocker.block_calls == [(RiskSignal.UNUSUAL_ACTIVITY.value, _NOW)]
    assert writer.entries[0].result == "stopped_by_risk"
    assert writer.entries[0].signal is RiskSignal.UNUSUAL_ACTIVITY
    assert page.wheel_calls == []
    assert sleeper.durations == []
    assert page.content_calls == 0


# Escenario 20: freno sesión cerrada (RF-20)


@pytest.mark.parametrize(
    ("url", "title"),
    [
        ("https://www.linkedin.com/login", "LinkedIn"),
        ("https://www.linkedin.com/authwall", "LinkedIn"),
        ("https://www.linkedin.com/jobs/search/", "Sign in"),
        ("https://www.linkedin.com/jobs/search/", "Inicia sesión"),
    ],
)
def test_brake_session_closed_stops(url: str, title: str) -> None:
    page = PageDouble(content="", landing=(url,), title=title)
    sleeper = FakeSleeper()
    brake, blocker, writer = _real_brake()

    with pytest.raises(RiskDetectedError) as exc_info:
        _search(page, sleeper=sleeper).collect_cards(_STEP, brake=brake)

    assert exc_info.value.signal is RiskSignal.SESSION_CLOSED
    assert blocker.block_calls == [(RiskSignal.SESSION_CLOSED.value, _NOW)]
    assert writer.entries[0].result == "stopped_by_risk"
    assert writer.entries[0].signal is RiskSignal.SESSION_CLOSED
    assert page.wheel_calls == []
    assert sleeper.durations == []
    assert page.content_calls == 0


# Escenario 21: freno en cada página (RF-19, RF-20, CB-19, CB-20)


def test_brake_observe_called_every_page() -> None:
    events: list[Event] = []
    steps = [_step("a"), _step("b"), _step("c")]
    page = PageDouble(
        content=_many_cards_html(2), url=_SEARCH_URL, title=_TITLE, events=events
    )
    brake = BrakeDouble(events=events)
    search = _search(page, sleeper=FakeSleeper())

    offers, _ = search.collect_offers(
        steps,
        brake=brake,
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )

    observes = [event for event in events if event[0] == "observe"]
    kinds = [event[0] for event in events]
    detail_urls = [offer.url for offer in offers]
    # Tres `observe` por búsqueda (carga, tras la búsqueda y tras el scroll) y
    # dos por detalle (carga y tras la lectura). Sin señal se continúa.
    expected_urls = []
    for _ in steps:
        expected_urls += [LINKEDIN_JOBS_SEARCH_URL, _RESULTS_URL, _RESULTS_URL]
    for url in detail_urls:
        expected_urls += [url, url]
    assert [event[1] for event in observes] == expected_urls
    assert [event[2] for event in observes] == [_TITLE] * len(observes)
    assert offers
    assert len(brake.observe_calls) == len(observes) == kinds.count("observe")
    # Por página: `content` antes de `observe`, y `observe` antes del `wheel`.
    pages: list[list[Event]] = []
    current: list[Event] | None = None
    for event in events:
        if event[0] == "goto":
            current = []
            pages.append(current)
        if current is not None:
            current.append(event)
    for page_events in pages:
        page_kinds = [event[0] for event in page_events]
        if "observe" in page_kinds:
            observed = page_kinds.index("observe")
            if "wheel" in page_kinds:
                assert observed < page_kinds.index("wheel")


def test_brake_signal_on_any_page_stops_all() -> None:
    # La segunda búsqueda aterriza en un checkpoint: la primera se completa y la
    # segunda frena antes de escribir su consulta.
    checkpoint = "https://www.linkedin.com/checkpoint/challenge"
    page = PageDouble(
        content=_many_cards_html(2),
        title=_TITLE,
        landing=(None, checkpoint),
    )
    brake, blocker, _ = _real_brake()

    with pytest.raises(RiskDetectedError):
        _search(page, sleeper=FakeSleeper()).collect_offers(
            [_step("a"), _step("b"), _step("c")],
            brake=brake,
            budget=_budget(),
            criteria=_criteria(),
            seen_ids=frozenset(),
        )

    # Se para todo: no se sigue navegando ni se escribe la tercera consulta.
    assert [u for u, _ in page.goto_calls] == [LINKEDIN_JOBS_SEARCH_URL] * 2
    assert _typed(page) == ["a"]
    assert blocker.is_blocked


def test_run_blocked_error_propagates() -> None:
    page = PageDouble(content="", url=_SEARCH_URL)
    brake = BrakeDouble(error=RunBlockedError("bloqueado"))
    with pytest.raises(RunBlockedError):
        _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)
    assert page.wheel_calls == []
    assert page.content_calls == 0


def test_run_blocked_error_when_prior_block() -> None:
    blocker = FakeRunBlocker(blocked=True)
    writer = FakeRunLogWriter()
    brake = build_run_brake(blocker, writer, clock=FakeClock())
    page = PageDouble(content="", url=_SEARCH_URL)

    with pytest.raises(RunBlockedError):
        brake.start(limits=_limits())  # `RunBlockedError` al empezar; bloqueo previo

    # No se abre nada; no se añade bloqueo nuevo; no se escribe registro.
    assert page.goto_calls == []
    assert blocker.block_calls == []
    assert writer.entries == []


def test_risk_detected_error_not_silenced() -> None:
    page = PageDouble(content="", url=_SEARCH_URL, title="captcha")
    brake, _, _ = _real_brake()
    with pytest.raises(RiskDetectedError):
        _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)


# CB-21: error de Playwright no se silencia; no se emite tarjeta


def test_playwright_error_not_silenced() -> None:
    class BrokenMouse(MouseDouble):
        def wheel(self, delta_x: int, delta_y: int) -> None:
            if self.where == "wheel":
                raise RuntimeError("wheel falló")
            super().wheel(delta_x, delta_y)

    class BrokenPage(PageDouble):
        def __init__(self, where: str) -> None:
            super().__init__(content="", url=_SEARCH_URL)
            self.where = where
            broken_mouse = BrokenMouse(self)
            broken_mouse.where = where
            self.mouse = broken_mouse

        def goto(self, url: str, *, wait_until: str | None = None, **_: Any) -> None:
            if self.where == "goto":
                raise RuntimeError("goto falló")
            super().goto(url, wait_until=wait_until)

        def wait_for_load_state(
            self, state: str | None = None, *_: Any, **__: Any
        ) -> None:
            if self.where == "wait_for_load_state":
                raise RuntimeError("wait falló")
            super().wait_for_load_state(state)

        def title(self) -> str:
            if self.where == "title":
                raise RuntimeError("title falló")
            return super().title()

        def content(self) -> str:
            if self.where == "content":
                raise RuntimeError("content falló")
            return super().content()

    for where in ("goto", "wait_for_load_state", "title", "wheel", "content"):
        page = BrokenPage(where)
        with pytest.raises(RuntimeError):
            _search(page, sleeper=FakeSleeper()).collect_cards(
                _STEP, brake=BrakeDouble()
            )


# Escenario 22: sin acciones / solo lectura (RF-08, RF-22, RF-24, RF-25)


def test_read_only_no_input_no_click_no_login() -> None:
    # Solo la búsqueda escribe: la consulta en la caja y, con ubicación o fecha, los
    # clics de sus filtros. Ningún clic en tarjetas, sin login, sin perfiles.
    events: list[Event] = []
    page = PageDouble(
        content=_fixture("linkedin_jobs_page.html"), url=_SEARCH_URL, events=events
    )
    brake = BrakeDouble(events=events)
    search = _search(page, sleeper=FakeSleeper(), scroll_steps=2)

    offers, result = search.collect_offers(
        [_STEP],
        brake=brake,
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )

    assert page.unknown_calls == []
    used_kinds = {event[0] for event in events}
    assert not _FORBIDDEN_PAGE_CALLS.intersection(used_kinds)
    assert used_kinds <= {
        "goto",
        "wait_for_load_state",
        "observe",
        "title",
        "wheel",
        "content",
        "ui",
    }
    # Las acciones de página son solo las de la búsqueda: sin clic, sin ubicación
    # ni fecha en este paso, la consulta se escribe y se pulsa Enter.
    ui_actions = {call[0] for call in page.ui_calls}
    assert ui_actions <= {
        "fill",
        "press",
        "wait_for_url",
        "wait_for",
        "inner_text",
        "count",
    }
    assert _clicks(page) == []
    # El scroll usa la rueda: eventos reales, sin JavaScript inyectado.
    assert all((dx, dy) == (0, _SCROLL_PIXELS) for dx, dy in page.wheel_calls)
    # `goto` solo a la página base de búsqueda y, de solo lectura, al detalle de
    # las ofertas emitidas; no login; no perfiles.
    search_gotos = [u for u, _ in page.goto_calls if "/jobs/view/" not in u]
    detail_gotos = [u for u, _ in page.goto_calls if "/jobs/view/" in u]
    assert search_gotos == [LINKEDIN_JOBS_SEARCH_URL]
    assert detail_gotos == [offer.url for offer in offers]
    assert all("/login" not in u and "/authwall" not in u for u, _ in page.goto_calls)
    assert all("/in/" not in u for u, _ in page.goto_calls)
    assert result.profiles_visited == 0
    assert offers
    assert all(wait == "domcontentloaded" for _, wait in page.goto_calls)


# Escenario 23: integración `ChromeSession`/`BrowserSession` (RF-21, RNF-02, RNF-03)


def test_integration_chrome_session(tmp_path: Path) -> None:
    session = ChromeSession(
        profile_dir=tmp_path / "chrome-profile",
        port_file=tmp_path / "data" / "chrome-port",
    )
    # `BrowserSession` (protocolo de sesión) sin `start`; `ChromeSession` sigue.
    assert isinstance(session, BrowserSession)
    members = {
        name
        for name, member in vars(BrowserSession).items()
        if callable(member) and not name.startswith("_")
    }
    assert members == {"connect", "first_login", "close"}
    assert not hasattr(BrowserSession, "connect_over_cdp")
    assert not hasattr(BrowserSession, "start")
    assert not hasattr(session, "start")
    assert callable(session.connect)
    assert callable(session.first_login) and callable(session.close)
    # `sleep` sigue disponible; el arrendamiento de puerto ya no existe.
    assert callable(sleep)

    # `Criteria`/`storage` intactos; `Limits.fit_threshold` sigue; `Modality`.
    criteria = _criteria()
    assert criteria.limits.fit_threshold == 70
    assert criteria.limits.max_searches == 3
    assert criteria.limits.max_offers_opened == 30
    assert criteria.limits.max_profiles_visited == 3
    assert Modality.REMOTE.value == "remote"

    # `detect_risk`, `RunBrake`, `RunBlocker`, `RunLogWriter`, `VolumeBudget`,
    # `HumanPacer`/`pacer`, `sleep`, `deduplicate_offers`, `JobOffer` intactos.
    assert detect_risk(url="https://www.linkedin.com/jobs/search/", title="") is None
    assert callable(startup_delay) and callable(between_steps_delay)
    assert callable(reading_delay)
    assert isinstance(_budget(), VolumeBudget)
    assert JobOffer is not None

    # El adaptador obtiene una página (`Any`) y funciona con `RunBrake`.
    page = PageDouble(content=_fixture("linkedin_jobs_page.html"), url=_SEARCH_URL)
    sleeper = FakeSleeper()
    brake, _, _ = _real_brake()
    offers, _ = LinkedInJobSearch(page, sleeper=sleeper).collect_offers(
        [_STEP],
        brake=brake,
        budget=volume_budget(criteria.limits),
        criteria=criteria,
        seen_ids=frozenset(),
    )
    assert offers
    assert deduplicate_offers(offers, set()) == offers
    assert sleeper.durations


# Escenario 24: datos personales y seguridad (RF-23..26, CB-24)


def test_no_personal_data_persisted_no_secrets_no_query_in_log() -> None:
    page = PageDouble(content=_fixture("linkedin_jobs_page.html"), title=_TITLE)
    brake, blocker, _ = _real_brake()
    search = _search(page, sleeper=FakeSleeper())

    offers, budget = search.collect_offers(
        [_step("backend", location="España", posted_within="r86400")],
        brake=brake,
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )

    # Solo campos mínimos; sin datos personales; sin inventar. El detalle del
    # fixture no trae encabezado «Descripción» ni equipo de contratación.
    for offer in offers:
        assert offer.modality is Modality.UNKNOWN
        assert offer.description is None
        assert offer.hiring_contact is None
        assert offer.salary is None
        assert offer.seniority is None
        assert offer.contract_type is None
        assert offer.sector is None
        assert offer.url == f"https://www.linkedin.com/jobs/view/{offer.linkedin_id}"

    # `VolumeBudget` no transporta `fit_threshold`; no se persiste oferta raspada.
    assert not hasattr(budget, "fit_threshold")
    assert budget.profiles_visited == 0
    assert blocker.block_calls == []  # sin señal, sin bloqueo

    # El registro de la ejecución guarda la URL sin consulta ni fragmento.
    writer = FakeRunLogWriter()
    blocker2 = FakeRunBlocker()
    brake2 = build_run_brake(blocker2, writer, clock=FakeClock())
    brake2.start(limits=_limits())
    brake2.observe(url=_RESULTS_URL + "?keywords=backend&geoId=105646813", title=_TITLE)
    brake2.finish(result="completed")
    pages = writer.entries[0].pages
    assert len(pages) == 1
    recorded = pages[0].url
    assert recorded == _RESULTS_URL
    assert "?" not in recorded and "#" not in recorded
    assert "keywords" not in recorded and "geoId" not in recorded
    assert "f_TPR" not in recorded
    assert "li_at" not in recorded and ".env" not in recorded
    assert not hasattr(brake2, "send") and not hasattr(brake2, "publish")


# TASK-07: abrir ofertas — escenarios 1, 2, 5, 6, 7, 9 y CB-02 a CB-05
# (fixtures nuevos `linkedin_job_detail*.html`, dobles de página, `sleeper`
# inyectado; sin red ni LinkedIn real, RNF-03).


def test_open_offer_enriches_card_from_detail_fixture() -> None:
    card = _card(
        "4100000001", title="Ingeniero/a de datos", company="Fábrica Ficticia S.L."
    )
    page = PageDouble(
        url=_SEARCH_URL,
        contents={card.url: _fixture("linkedin_job_detail.html")},
    )
    sleeper = FakeSleeper()
    brake = BrakeDouble()

    offer = _search(page, sleeper=sleeper).open_offer(card, brake=brake)

    # Solo lectura: navegar la URL de la tarjeta, esperar carga, freno, pausa de
    # lectura, un desplazamiento con la rueda, espera y segundo freno; sin
    # escritura.
    assert page.goto_calls == [(card.url, "domcontentloaded")]
    assert page.wait_for_load_state_calls == ["domcontentloaded", "domcontentloaded"]
    assert brake.observe_calls == [(card.url, _TITLE), (card.url, _TITLE)]
    assert page.wheel_calls == [(0, _SCROLL_PIXELS)]
    assert page.unknown_calls == []
    assert page.content_calls == 1
    assert len(sleeper.durations) == 1
    assert sleeper.durations[0] >= 0.5

    # Conserva los campos de la tarjeta; añade descripción y contacto.
    assert offer is not card
    assert offer.linkedin_id == card.linkedin_id
    assert offer.title == card.title
    assert offer.company == card.company
    assert offer.location == card.location
    assert offer.modality is card.modality
    assert offer.url == card.url
    assert offer.description == _DETAIL_DESCRIPTION
    assert offer.hiring_contact == _DETAIL_CONTACT

    # Solo los dos textos: sin HTML, sin secciones vecinas, sin otros campos.
    assert "<" not in offer.description
    assert "<" not in offer.hiring_contact
    assert "Formación anual" not in offer.description
    assert "Acerca de la empresa" not in offer.description
    assert "hace productos" not in offer.hiring_contact
    assert "Ingeniero/a de datos" not in offer.description


def test_open_offer_without_team_block_leaves_hiring_contact_none() -> None:
    card = _card(
        "4100000002", title="Analista de datos", company="Productos Inventados S.A."
    )
    page = PageDouble(
        url=_SEARCH_URL,
        contents={card.url: _fixture("linkedin_job_detail_no_team.html")},
    )

    offer = _search(page, sleeper=FakeSleeper()).open_offer(card, brake=BrakeDouble())

    assert offer.description == _NO_TEAM_DESCRIPTION
    assert offer.hiring_contact is None


# RF-06: `open_offer` copia señales y tamaño del detalle a la oferta. HTML
# ficticio en línea; los textos de señal fuera de «Descripción» y de contacto.

_DETAIL_WITH_SIGNALS = """<main>
  <section class="topcard">
    <h1>Ingeniero backend</h1>
    <p>Empresa Ficticia S.L. · Sevilla, España</p>
    <p>Empresa verificada</p>
    <p>Fundada en 2015 · 51–200 empleados</p>
  </section>
  <h2>Descripción</h2>
  <p>Desarrollar APIs en Python. Empresa verificada con 900 empleados.</p>
  <h2>Acerca de la empresa</h2>
  <p>Republicada hace dos semanas.</p>
</main>"""

_DETAIL_WITHOUT_SIGNALS = """<main>
  <h2>Descripción</h2>
  <p>Desarrollar APIs en Python.</p>
  <h2>Requisitos</h2>
  <p>Tres años de experiencia.</p>
</main>"""


def test_open_offer_copies_trust_signals_and_size_from_detail() -> None:
    card = _card("4100000021", title="Ingeniero backend", company="Empresa Ficticia")
    page = PageDouble(url=_SEARCH_URL, contents={card.url: _DETAIL_WITH_SIGNALS})

    offer = _search(page, sleeper=FakeSleeper()).open_offer(card, brake=BrakeDouble())

    assert offer.company_trust_signals == (
        "verified_page",
        "employee_count",
        "company_age",
        "repost",
    )
    assert offer.company_size == (51, 200)
    # Los campos de tarjeta y la descripción se conservan junto a los nuevos.
    assert offer.linkedin_id == card.linkedin_id
    assert offer.title == card.title
    assert offer.description == (
        "Desarrollar APIs en Python. Empresa verificada con 900 empleados."
    )
    assert offer.hiring_contact is None
    # La tarjeta de entrada no se modifica.
    assert card.company_trust_signals == ()
    assert card.company_size is None


def test_open_offer_without_signals_or_size_gives_empty_list_and_none() -> None:
    # CB-09 en el adaptador: sin señales ni tamaño en el detalle, no es error.
    card = _card("4100000022", title="Analista", company="Empresa Ficticia")
    page = PageDouble(url=_SEARCH_URL, contents={card.url: _DETAIL_WITHOUT_SIGNALS})

    offer = _search(page, sleeper=FakeSleeper()).open_offer(card, brake=BrakeDouble())

    assert offer.company_trust_signals == ()
    assert offer.company_size is None
    assert offer.description == "Desarrollar APIs en Python."


def test_card_excluded_before_open_never_navigates() -> None:
    # Escenario 1: excluida por título con los datos de la tarjeta.
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Datos Dos"),
        ("4100000003", "Analista 3 prácticas", "Datos Tres"),
    )
    events: list[Event] = []
    page = PageDouble(content=_cards_html(cards), url=_SEARCH_URL, events=events)
    brake = BrakeDouble(events=events)
    budget = _budget()

    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=brake,
        budget=budget,
        criteria=_criteria_excluding(title_words=("prácticas",)),
        seen_ids=frozenset(),
    )

    detail_gotos = [u for u, _ in page.goto_calls if "/jobs/view/" in u]
    assert detail_gotos == [_view_url("4100000001"), _view_url("4100000002")]
    assert _view_url("4100000003") not in detail_gotos
    assert [offer.linkedin_id for offer in offers] == ["4100000001", "4100000002"]
    # La excluida antes de abrir no avanza la cuenta de ofertas abiertas.
    assert result.offers_opened == 2
    assert budget.offers_opened == 0  # el presupuesto de entrada no se muta
    kinds = [event[0] for event in events]
    assert kinds.count("goto") == 3  # una búsqueda y dos detalles


def test_seen_id_never_opens() -> None:
    # Escenario 2: el ID visto por parámetro no se abre ni se devuelve.
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Datos Dos"),
    )
    page = PageDouble(content=_cards_html(cards), url=_SEARCH_URL)

    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=frozenset({"4100000002"}),
    )

    detail_gotos = [u for u, _ in page.goto_calls if "/jobs/view/" in u]
    assert detail_gotos == [_view_url("4100000001")]
    assert [offer.linkedin_id for offer in offers] == ["4100000001"]
    assert result.offers_opened == 1

    # CB-02: vistos vacío → todas las que superan el primer filtro se abren.
    empty_seen_page = PageDouble(content=_cards_html(cards), url=_SEARCH_URL)
    offers_all, result_all = _search(
        empty_seen_page, sleeper=FakeSleeper()
    ).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert [offer.linkedin_id for offer in offers_all] == ["4100000001", "4100000002"]
    assert [u for u, _ in empty_seen_page.goto_calls if "/jobs/view/" in u] == [
        _view_url("4100000001"),
        _view_url("4100000002"),
    ]
    assert result_all.offers_opened == 2


def test_offer_discarded_by_description_still_consumes_open() -> None:
    # Escenario 5: supera el primer filtro; la descripción del detalle la
    # descarta; la apertura queda consumida.
    cards = (("4100000001", "Analista 1", "Datos Uno"),)
    page = PageDouble(
        content=_cards_html(cards),
        url=_SEARCH_URL,
        contents={_view_url("4100000001"): _fixture("linkedin_job_detail.html")},
    )

    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(),
        criteria=_criteria_excluding(description_words=("presencial",)),
        seen_ids=frozenset(),
    )

    assert offers == ()
    assert result.offers_opened == 1
    assert [u for u, _ in page.goto_calls if "/jobs/view/" in u] == [
        _view_url("4100000001")
    ]


def test_offer_limit_reached_stops_opening() -> None:
    # Escenario 6: cuenta ya igual al máximo → no abre ningún detalle más.
    cards = tuple((f"410000000{i}", f"Analista {i}", f"Datos {i}") for i in (1, 2, 3))
    page = PageDouble(content=_cards_html(cards), url=_SEARCH_URL)
    reached = _budget(offers_opened=2, max_offers_opened=2)

    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=reached,
        criteria=_criteria(),
        seen_ids=frozenset(),
    )

    assert offers == ()
    assert [u for u, _ in page.goto_calls if "/jobs/view/" in u] == []
    assert result.offers_opened == 2
    assert result.offer_limit_reached()
    assert result.searches == 1  # la búsqueda sí se hizo

    # Con una apertura disponible: abre una y para al llegar al tope (CB-03
    # con máximo cero lo cubre `test_collect_offers_max_offers_zero_emits_nothing`).
    page_next = PageDouble(content=_cards_html(cards), url=_SEARCH_URL)
    almost = _budget(offers_opened=2, max_offers_opened=3)
    offers_next, result_next = _search(page_next, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=almost,
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    assert [u for u, _ in page_next.goto_calls if "/jobs/view/" in u] == [
        offers_next[0].url
    ]
    assert len(offers_next) == 1
    assert result_next.offers_opened == 3


def test_risk_and_blocked_errors_propagate_on_detail_open() -> None:
    # Escenario 7, caso señal: la página de detalle dispara el freno.
    checkpoint = "https://www.linkedin.com/checkpoint/challenge"
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Datos Dos"),
    )
    events: list[Event] = []
    page = PageDouble(
        content=_cards_html(cards),
        url=_SEARCH_URL,
        redirects={_view_url("4100000002"): checkpoint},
        events=events,
    )
    brake, blocker, writer = _real_brake()
    budget = _budget()

    with pytest.raises(RiskDetectedError) as exc_info:
        _search(page, sleeper=FakeSleeper()).collect_offers(
            [_STEP],
            brake=brake,
            budget=budget,
            criteria=_criteria(),
            seen_ids=frozenset(),
        )

    # Se propaga con su forma actual: señal y mensaje, sin contenido añadido.
    assert exc_info.value.signal is RiskSignal.CAPTCHA
    assert str(exc_info.value) == str(RiskDetectedError(RiskSignal.CAPTCHA))
    assert "/jobs/view/" not in str(exc_info.value)
    assert blocker.is_blocked
    assert writer.entries[0].result == "stopped_by_risk"
    assert [u for u, _ in page.goto_calls if "/jobs/view/" in u] == [
        _view_url("4100000001"),
        _view_url("4100000002"),
    ]
    # El HTML se leyó para detectar la señal, pero tras el freno no se desplaza
    # ni se vuelve a leer para extraer el detalle.
    last_goto = max(index for index, event in enumerate(events) if event[0] == "goto")
    after = [event[0] for event in events[last_goto + 1 :]]
    assert "wheel" not in after
    assert after.count("content") == 1
    assert budget.offers_opened == 0  # el de entrada no se muta

    # Escenario 7, caso bloqueo previo: `RunBlockedError` al intentar abrir.
    pre_blocked = FakeRunBlocker(blocked=True)
    prior = build_run_brake(pre_blocked, FakeRunLogWriter(), clock=FakeClock())
    with pytest.raises(RunBlockedError) as start_exc:
        prior.start(limits=_limits())
    message = str(start_exc.value)

    page_blocked = PageDouble(content=_cards_html(cards[:1]), url=_SEARCH_URL)
    budget_blocked = _budget()
    with pytest.raises(RunBlockedError) as blocked:
        _search(page_blocked, sleeper=FakeSleeper()).collect_offers(
            [_STEP],
            brake=DetailBlockingBrake(message=message),
            budget=budget_blocked,
            criteria=_criteria(),
            seen_ids=frozenset(),
        )

    assert str(blocked.value) == message  # sin silenciar ni cambiar su forma
    assert [u for u, _ in page_blocked.goto_calls if "/jobs/view/" in u] == [
        _view_url("4100000001")
    ]
    # Una lectura para extraer las tarjetas de la búsqueda y otra para leer el
    # detalle bloqueado; el freno del detalle no necesita más HTML.
    assert page_blocked.content_calls == 3
    assert budget_blocked.offers_opened == 0


def test_offers_opened_counts_pages_actually_opened() -> None:
    # Escenario 9: vistas, excluidas antes de abrir, descartadas tras abrir;
    # `offers_opened` igual al número de `/jobs/view/` efectivamente abiertos.
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Datos Dos"),
        ("4100000003", "Analista 3 prácticas", "Datos Tres"),
        ("4100000004", "Analista 4", "Datos Cuatro"),
    )
    detail = _fixture("linkedin_job_detail.html")
    page = PageDouble(
        content=_cards_html(cards),
        url=_SEARCH_URL,
        contents={
            _view_url("4100000001"): _fixture("linkedin_job_detail_no_team.html"),
            _view_url("4100000004"): detail,
        },
    )

    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(),
        criteria=_criteria_excluding(
            title_words=("prácticas",), description_words=("presencial",)
        ),
        seen_ids=frozenset({"4100000002"}),
    )

    detail_gotos = [u for u, _ in page.goto_calls if "/jobs/view/" in u]
    assert detail_gotos == [_view_url("4100000001"), _view_url("4100000004")]
    assert result.offers_opened == len(detail_gotos) == 2
    # Solo una emitida: la otra fue abierta y descartada por descripción.
    assert [offer.linkedin_id for offer in offers] == ["4100000001"]
    assert offers[0].description == _NO_TEAM_DESCRIPTION
    assert offers[0].hiring_contact is None


@pytest.mark.parametrize(
    ("failing", "error"),
    [("goto", TimeoutError), ("content", RuntimeError)],
)
def test_navigation_failure_propagates_without_counting(
    failing: str, error: type[Exception]
) -> None:
    # CB-04: error técnico en la apertura del detalle; no se silencia y la
    # apertura no consumida no cuenta.
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Datos Dos"),
    )
    page = DetailFailingPage(
        failing=failing, content=_cards_html(cards), url=_SEARCH_URL
    )
    budget = _budget()

    with pytest.raises(error):
        _search(page, sleeper=FakeSleeper()).collect_offers(
            [_STEP],
            brake=BrakeDouble(),
            budget=budget,
            criteria=_criteria(),
            seen_ids=frozenset(),
        )

    detail_gotos = [u for u, _ in page.goto_calls if "/jobs/view/" in u]
    assert len(detail_gotos) <= 1  # la segunda tarjeta no se intenta
    assert budget.offers_opened == 0


def test_seen_ids_not_mutated() -> None:
    # CB-05: el conjunto recibido por el paso no se modifica al abrir.
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Datos Dos"),
    )
    seen = frozenset({"4100000002"})

    offers, _ = _search(
        PageDouble(content=_cards_html(cards), url=_SEARCH_URL), sleeper=FakeSleeper()
    ).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=seen,
    )

    assert seen == frozenset({"4100000002"})
    assert [offer.linkedin_id for offer in offers] == ["4100000001"]

    # Reutilizar el mismo conjunto da el mismo resultado: no se consume.
    page_again = PageDouble(content=_cards_html(cards), url=_SEARCH_URL)
    offers_again, _ = _search(page_again, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=seen,
    )
    assert [offer.linkedin_id for offer in offers_again] == ["4100000001"]


def test_description_absent_stops_working_as_filter_without_error() -> None:
    # Riesgo mitigado (plan): detalle sin «Descripción» → el filtro por
    # descripción no actúa y no lanza; las reglas de campos de tarjeta siguen.
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Consulatoria Ficticia"),
    )
    page = PageDouble(
        content=_cards_html(cards),
        url=_SEARCH_URL,
        contents={
            _view_url("4100000001"): (
                "<html><body><p>Página sin encabezados.</p></body></html>"
            )
        },
    )

    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=BrakeDouble(),
        budget=_budget(),
        criteria=_criteria_excluding(
            description_words=("presencial",),
            companies=("Consulatoria Ficticia",),
        ),
        seen_ids=frozenset(),
    )

    assert offers[0].linkedin_id == "4100000001"
    assert offers[0].description is None
    assert offers[0].hiring_contact is None
    assert result.offers_opened == 1
    assert _view_url("4100000002") not in [
        u for u, _ in page.goto_calls if "/jobs/view/" in u
    ]


def test_hiring_contact_not_persisted(tmp_path: Path) -> None:
    # RF-09, RF-10: el contacto vive solo en memoria; el log de ejecuciones
    # no lleva nombres, ni descripción, ni HTML; sin ficheros nuevos.
    cards = (("4100000001", "Analista 1", "Datos Uno"),)
    page = PageDouble(
        content=_cards_html(cards),
        url=_SEARCH_URL,
        contents={_view_url("4100000001"): _fixture("linkedin_job_detail.html")},
    )
    brake, blocker, writer = _real_brake()

    offers, result = _search(page, sleeper=FakeSleeper()).collect_offers(
        [_STEP],
        brake=brake,
        budget=_budget(),
        criteria=_criteria(),
        seen_ids=frozenset(),
    )
    brake.finish(result="completed")

    # En memoria sí está enriquecida la oferta.
    assert offers[0].description == _DETAIL_DESCRIPTION
    assert offers[0].hiring_contact == _DETAIL_CONTACT
    assert result.profiles_visited == 0
    assert blocker.block_calls == []

    assert len(writer.entries) == 1
    entry = writer.entries[0]
    keys = {field.name for field in dataclasses.fields(entry)}
    assert keys == {
        "started_at",
        "finished_at",
        "pages",
        "max_searches",
        "max_offers_opened",
        "max_profiles_visited",
        "signal",
        "result",
        "signal_marker",
        "signal_origin",
        "notices",
    }
    assert "hiring_contact" not in keys
    text = json.dumps(dataclasses.asdict(entry), default=str)
    for forbidden in (
        "hiring_contact",
        "Nuria Vega",
        "Iván Cordero",
        "Responsable de selección",
        "Conoce al equipo",
        _DETAIL_DESCRIPTION,
        "<p>",
    ):
        assert forbidden not in text

    # Sin ficheros nuevos: la recolección no escribe nada en disco.
    assert list(tmp_path.rglob("*")) == []


# Ronda 2: freno con frames vivos (RF-02, RF-03, RF-04, RNF-02; escenarios 3 y
# 4). El challenge entra como frame durante el desplazamiento; la URL del frame
# lleva un identificador de sesión que no debe aparecer en registros ni errores.

_SESSION_FRAME = (
    "https://www.linkedin.com/checkpoint/challenge?session=sesion-ficticia-31"
)
_BENIGN_FRAME = "https://www.linkedin.com/jobs/ads/frame"
_NEW_FRAME = "https://www.linkedin.com/jobs/tracking?session=sesion-ficticia-31"
_FRESH_CONTENT = "<main>Contenido leído tras el desplazamiento.</main>"


class FrameOnWheelMouse(MouseDouble):
    """Rueda que añade un frame a la página la primera vez y cambia su contenido."""

    def __init__(
        self,
        page: PageDouble,
        frame_url: str,
        *,
        content_after: str | None = None,
    ) -> None:
        super().__init__(page)
        self._frame_url = frame_url
        self._content_after = content_after

    def wheel(self, delta_x: int, delta_y: int) -> None:
        super().wheel(delta_x, delta_y)
        if self._frame_url not in [frame.url for frame in self._page.frames]:
            self._page.frames.append(FrameDouble(self._frame_url))
        if self._content_after is not None:
            self._page.content_value = self._content_after


def _page_with_frame_on_wheel(
    *,
    frame_url: str,
    content: str,
    content_after: str | None = None,
    events: list[Event] | None = None,
) -> PageDouble:
    page = PageDouble(content=content, url=_SEARCH_URL, events=events)
    page.mouse = FrameOnWheelMouse(page, frame_url, content_after=content_after)
    return page


def test_collect_cards_frena_si_el_challenge_aparece_tras_el_scroll() -> None:
    cards = (("4100000001", "Analista 1", "Datos Uno"),)
    page = _page_with_frame_on_wheel(
        frame_url=_SESSION_FRAME,
        content=_cards_html(cards),
        content_after=_FRESH_CONTENT,
    )
    brake, blocker, writer = _real_brake()
    sleeper = FakeSleeper()

    with pytest.raises(RiskDetectedError) as exc_info:
        _search(page, sleeper=sleeper).collect_cards(_STEP, brake=brake)

    # Las dos primeras observaciones no ven señal; la tercera, tras el scroll, sí.
    assert exc_info.value.signal is RiskSignal.CAPTCHA
    assert page.content_calls == 1
    assert page.wheel_calls == [(0, _SCROLL_PIXELS)] * _SCROLL_STEPS
    # Sin lectura de extracción: pausas de inicio, de estabilización y entre pasos.
    assert len(sleeper.durations) == _SCROLL_STEPS + 3
    assert blocker.is_blocked
    assert len(writer.entries) == 1
    assert writer.entries[0].result == "stopped_by_risk"
    assert writer.entries[0].signal is RiskSignal.CAPTCHA
    # La URL del frame, con su identificador de sesión, no sale en nada.
    assert "sesion-ficticia-31" not in str(exc_info.value)
    assert "li.protechts.net" not in str(exc_info.value)
    serialized = json.dumps(dataclasses.asdict(writer.entries[0]), default=str)
    assert "sesion-ficticia-31" not in serialized
    assert "li.protechts.net" not in serialized
    assert _SESSION_FRAME not in serialized


def test_collect_cards_observa_tres_veces_con_frames_antes_y_despues_del_scroll() -> (
    None
):
    cards = (
        ("4100000001", "Analista 1", "Datos Uno"),
        ("4100000002", "Analista 2", "Datos Dos"),
    )
    events: list[Event] = []
    first_html = _cards_html(cards)
    page = PageDouble(
        content=first_html,
        url=_SEARCH_URL,
        events=events,
        frame_urls=(_BENIGN_FRAME,),
    )
    page.mouse = FrameOnWheelMouse(page, _NEW_FRAME, content_after=_FRESH_CONTENT)
    brake = BrakeDouble(events=events)

    offers = _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    # Cada observación recibe los frames visibles de su momento: tras la carga,
    # tras la búsqueda (sin el frame nuevo) y tras el scroll.
    assert brake.frame_urls_calls == [
        (_BENIGN_FRAME,),
        (_BENIGN_FRAME,),
        (_BENIGN_FRAME, _NEW_FRAME),
    ]
    # Conserva las tarjetas previas cuando el contenido cambia tras el scroll.
    assert [offer.linkedin_id for offer in offers] == [
        "4100000001",
        "4100000002",
    ]
    # Se leen tarjetas antes y después del scroll, con observación intermedia.
    kinds = [event[0] for event in events]
    observes = [index for index, kind in enumerate(kinds) if kind == "observe"]
    wheels = [index for index, kind in enumerate(kinds) if kind == "wheel"]
    contents = [index for index, kind in enumerate(kinds) if kind == "content"]
    assert len(observes) == 3
    assert observes[0] < contents[0] < observes[1] < wheels[0]
    assert wheels[-1] < observes[2]
    assert len(contents) == 2
    assert observes[2] < contents[1]


def test_open_offer_frena_si_el_challenge_aparece_tras_la_lectura() -> None:
    card = _card("4100000031", title="Ingeniero/a de datos", company="Fábrica")
    page = _page_with_frame_on_wheel(
        frame_url=_SESSION_FRAME,
        content=_fixture("linkedin_job_detail.html"),
        content_after=_FRESH_CONTENT,
    )
    page.url = _SEARCH_URL
    brake, blocker, writer = _real_brake()

    with pytest.raises(RiskDetectedError) as exc_info:
        _search(page, sleeper=FakeSleeper()).open_offer(card, brake=brake)

    assert exc_info.value.signal is RiskSignal.CAPTCHA
    assert page.wheel_calls == [(0, _SCROLL_PIXELS)]
    assert page.content_calls == 1
    assert blocker.is_blocked
    assert writer.entries[0].result == "stopped_by_risk"
    assert "sesion-ficticia-31" not in str(exc_info.value)
    serialized = json.dumps(dataclasses.asdict(writer.entries[0]), default=str)
    assert "sesion-ficticia-31" not in serialized
    assert _SESSION_FRAME not in serialized


def test_open_offer_observa_dos_veces_y_extrae_con_la_primera_lectura() -> None:
    card = _card("4100000032", title="Ingeniero/a de datos", company="Fábrica")
    events: list[Event] = []
    first_html = _fixture("linkedin_job_detail.html")
    page = PageDouble(
        content=first_html,
        url=_SEARCH_URL,
        events=events,
        frame_urls=(_BENIGN_FRAME,),
    )
    page.mouse = FrameOnWheelMouse(page, _NEW_FRAME, content_after=_FRESH_CONTENT)
    brake = BrakeDouble(events=events)

    offer = _search(page, sleeper=FakeSleeper()).open_offer(card, brake=brake)

    assert brake.frame_urls_calls == [
        (_BENIGN_FRAME,),
        (_BENIGN_FRAME, _NEW_FRAME),
    ]
    # El detalle sale de la primera lectura, no de la fresca tras el scroll.
    assert offer.description == _DETAIL_DESCRIPTION
    assert offer.hiring_contact == _DETAIL_CONTACT
    assert first_html  # la lectura inicial es la que se extrae
    kinds = [event[0] for event in events]
    observes = [index for index, kind in enumerate(kinds) if kind == "observe"]
    assert len(observes) == 2
    assert kinds.index("wheel") > observes[0]
    assert kinds.index("wheel") < observes[1]


# TASK-03, ronda 1: búsqueda por la caja y los filtros (escenarios 1 y 2, CB-03 a
# CB-05, CB-08). Nada de estas pruebas construye una URL con parámetros.

_FORBIDDEN_BUILT_KEYS = ("keywords=", "geoId=", "f_TPR=", "f_WT=")
_ALL_FILTERS_SELECTOR = "SearchResults_AllFiltersButton"
_LOCATION_TRIGGER_MARK = 'aria-label^="Ubicación "'
_LOCATION_BOX_MARK = "LocationTypeahead_TextEditor"
_DATE_QUICK_MARK = "Filtrar por Fecha de publicación"
_RESULTS_COUNTER_SELECTOR = 'div[componentkey="searchResultsHeaderComponent"]'


def _actions(page: PageDouble) -> list[tuple[str, str]]:
    return [(str(call[0]), str(call[1])) for call in page.ui_calls]


def _pressed(page: PageDouble) -> list[str]:
    return [str(call[2]) for call in page.ui_calls if call[0] == "press"]


def _filled(page: PageDouble, mark: str) -> list[str]:
    return [
        str(call[2])
        for call in page.ui_calls
        if call[0] == "fill" and mark in str(call[1])
    ]


def _assert_no_built_params(page: PageDouble) -> None:
    """Ninguna URL que el código pide al navegador lleva parámetros prohibidos."""
    requested = [url for url, _ in page.goto_calls] + [
        str(call[1]) for call in page.ui_calls if call[0] == "wait_for_url"
    ]
    assert requested
    for url in requested:
        assert not any(key in url for key in _FORBIDDEN_BUILT_KEYS)


def test_escenario_1_busqueda_por_la_caja_sin_parametros_en_la_url() -> None:
    page = PageDouble(content=_cards_html((("4100000001", "Analista", "Datos"),)))
    step = _step(
        "desarrollador backend remote",
        location="España",
        posted_within="r86400",
    )

    _search(page, sleeper=FakeSleeper()).collect_cards(step, brake=BrakeDouble())

    # La página base se abre sin parámetros y la consulta se escribe en la caja.
    assert page.goto_calls[0] == (LINKEDIN_JOBS_SEARCH_URL, "domcontentloaded")
    assert _filled(page, _QUERY_BOX_MARK) == ["desarrollador backend remote"]
    assert _pressed(page) == ["Enter"]
    # La consulta va antes que el filtro de ubicación.
    actions = _actions(page)
    query_index = next(
        index
        for index, (action, sel) in enumerate(actions)
        if action == "fill" and _QUERY_BOX_MARK in sel
    )
    location_index = next(
        index for index, (_, sel) in enumerate(actions) if _LOCATION_TRIGGER_MARK in sel
    )
    assert query_index < location_index
    _assert_no_built_params(page)


def test_la_ubicacion_se_escribe_en_su_caja_y_se_elige_la_opcion() -> None:
    page = PageDouble(content=_cards_html((("4100000001", "Analista", "Datos"),)))

    _search(page, sleeper=FakeSleeper()).collect_cards(
        _step("backend", location="España"), brake=BrakeDouble()
    )

    assert _filled(page, _LOCATION_BOX_MARK) == ["España"]
    clicks = _clicks(page)
    assert any(_LOCATION_TRIGGER_MARK in click for click in clicks)
    assert any("geoId=" in click for click in clicks)
    _assert_no_built_params(page)


def test_escenario_2_ubicacion_con_geo_id_distinto_es_error_de_validacion() -> None:
    page = PageDouble(
        content=_many_cards_html(3),
        option_href=f"{_RESULTS_URL}?geoId=999999999",
    )

    with pytest.raises(DomainError) as exc_info:
        _search(page, sleeper=FakeSleeper()).collect_offers(
            [_step("backend", location="España")],
            brake=BrakeDouble(),
            budget=_budget(),
            criteria=_criteria(),
            seen_ids=frozenset(),
        )

    assert exc_info.value.kind is Kind.VALIDATION
    assert exc_info.value.code == "search.location.geo_mismatch"
    # Ninguna oferta se abre: la opción no se elige.
    assert [u for u, _ in page.goto_calls if "/jobs/view/" in u] == []
    assert not any("geoId=" in click for click in _clicks(page))


def test_ubicacion_fuera_del_mapa_es_error_de_validacion_en_el_adaptador() -> None:
    page = PageDouble(content=_many_cards_html(3))

    with pytest.raises(DomainError) as exc_info:
        _search(page, sleeper=FakeSleeper()).collect_cards(
            _step("backend", location="Barcelona"), brake=BrakeDouble()
        )

    assert exc_info.value.code == "search.location.unknown_location"
    assert [u for u, _ in page.goto_calls if "/jobs/view/" in u] == []


def test_la_fecha_se_aplica_por_todos_los_filtros_y_no_por_el_desplegable() -> None:
    page = PageDouble(content=_cards_html((("4100000001", "Analista", "Datos"),)))

    _search(page, sleeper=FakeSleeper()).collect_cards(
        _step("backend", posted_within="r86400"), brake=BrakeDouble()
    )

    clicks = _clicks(page)
    # Orden: «Todos los filtros», radio de la fecha y «Mostrar resultados» en el aside.
    assert len(clicks) == 3
    assert _ALL_FILTERS_SELECTOR in clicks[0]
    assert 'aria-label="Últimas 24 horas"' in clicks[1]
    assert "aside" in clicks[2] and "Mostrar resultados" in clicks[2]
    assert not any(_DATE_QUICK_MARK in click for click in clicks)
    _assert_no_built_params(page)


@pytest.mark.parametrize(
    ("posted_within", "label"),
    [
        ("r604800", "Última semana"),
        ("r2592000", "Último mes"),
        ("r86400", "Últimas 24 horas"),
    ],
)
def test_cada_codigo_de_fecha_marca_su_radio(posted_within: str, label: str) -> None:
    page = PageDouble(content=_cards_html((("4100000001", "Analista", "Datos"),)))

    _search(page, sleeper=FakeSleeper()).collect_cards(
        _step("backend", posted_within=posted_within), brake=BrakeDouble()
    )

    assert f'aria-label="{label}"' in _clicks(page)[1]


def test_cb05_posted_within_vacio_no_aplica_fecha_ni_ubicacion() -> None:
    page = PageDouble(content=_cards_html((("4100000001", "Analista", "Datos"),)))

    _search(page, sleeper=FakeSleeper()).collect_cards(
        _step("backend", posted_within=""), brake=BrakeDouble()
    )

    assert _clicks(page) == []
    assert _filled(page, _LOCATION_BOX_MARK) == []


@pytest.mark.parametrize(
    ("missing", "step"),
    [
        ("typeahead-input", _step("backend")),
        ("LocationTypeahead", _step("backend", location="España")),
        (_ALL_FILTERS_SELECTOR, _step("backend", posted_within="r86400")),
    ],
)
def test_cb04_ancla_ausente_es_error_tecnico_sin_detalles(
    missing: str, step: SearchSteps
) -> None:
    page = MissingAnchorPage(missing=missing, content=_many_cards_html(3))
    brake, blocker, writer = _real_brake()

    with pytest.raises(LinkedInSearchError) as exc_info:
        _search(page, sleeper=FakeSleeper()).collect_cards(step, brake=brake)

    # Error técnico sin detalles internos; el freno no se activa por eso.
    assert str(exc_info.value) == "No se pudo completar la búsqueda en LinkedIn."
    assert missing not in str(exc_info.value)
    assert isinstance(exc_info.value.__cause__, TimeoutError)
    assert not blocker.is_blocked
    assert writer.entries == []
    assert [u for u, _ in page.goto_calls if "/jobs/view/" in u] == []


class MissingAnchorLocator(LocatorDouble):
    def _act(self, action: str, *args: Any) -> None:
        raise TimeoutError("ancla ausente")


class MissingAnchorPage(PageDouble):
    """Página en la que un ancla concreta no aparece nunca."""

    def __init__(self, *, missing: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._missing = missing

    def locator(self, selector: str, **kwargs: Any) -> LocatorDouble:
        if self._missing in selector:
            return MissingAnchorLocator(self, selector)
        return super().locator(selector, **kwargs)


def test_cb08_actualizando_sin_fin_es_error_tecnico_sin_contar_tarjetas() -> None:
    page = PageDouble(
        content=_many_cards_html(3),
        updating_forever=True,
        counter_reads=("25 resultados",),
    )
    brake, blocker, writer = _real_brake()

    with pytest.raises(LinkedInSearchError):
        _search(page, sleeper=FakeSleeper()).collect_cards(
            _step("backend", posted_within="r86400"), brake=brake
        )

    # Sin freno, sin contar tarjetas: no se lee el HTML tras la búsqueda.
    assert not blocker.is_blocked
    assert writer.entries == []
    assert page.content_calls == 0


def test_las_tarjetas_se_cuentan_tras_esperar_la_estabilizacion() -> None:
    events: list[Event] = []
    before = _cards_html((("4100000009", "Desactualizada", "Antigua"),))
    after = _cards_html(
        (
            ("4100000001", "Analista 1", "Datos Uno"),
            ("4100000002", "Analista 2", "Datos Dos"),
        )
    )
    page = PageDouble(
        content=before,
        after_search=after,
        events=events,
        counter_reads=("20 resultados", "25 resultados", "25 resultados"),
    )
    brake = BrakeDouble(events=events)

    offers = _search(page, sleeper=FakeSleeper()).collect_cards(
        _step("backend", posted_within="r86400"), brake=brake
    )

    # Se extraen las tarjetas del HTML posterior a la búsqueda, no del anterior.
    assert [offer.linkedin_id for offer in offers] == ["4100000001", "4100000002"]
    # El aviso se espera y el contador se lee antes de leer el HTML para contar.
    wait_index = events.index(("ui", "wait_for", f"text={_UPDATING_TEXT}"))
    counter_reads = [
        index
        for index, event in enumerate(events)
        if event == ("ui", "inner_text", _RESULTS_COUNTER_SELECTOR)
    ]
    counted = events.index(("content", 1))
    assert wait_index < counter_reads[0]
    assert counter_reads[-1] < counted
    assert len(counter_reads) == 3


# `Criteria` completo para `test_integration_chrome_session`.


def _criteria() -> Criteria:
    return Criteria(
        searches=(
            Search(
                roles=("backend",),
                locations=("Madrid",),
                modalities=(Modality.REMOTE, Modality.HYBRID),
                posted_within="f_TPR=r86400",
            ),
        ),
        limits=_limits(fit_threshold=70),
        preferences=Preferences(
            locations=("Madrid",),
            salary=SalaryPreference(minimum=36000, desired=50000),
            modality=Modality.REMOTE,
            desired_seniority=Seniority.MID,
            company_size=(CompanySize(minimum=11, maximum=50),),
            company_trust_signals=(),
        ),
        exclusions=Exclusions(
            title_words=(),
            description_words=(),
            technologies=(),
            required_languages=(),
            seniority=(),
            companies=(),
            sectors=(),
            contract_types=(),
        ),
        rubric=Rubric(
            stack_fit=30,
            seniority=15,
            modality_and_location=15,
            salary=15,
            company_trust=15,
            company_size=10,
        ),
        rules=Rules(missing_salary_does_not_penalize=True, company_trust_signals=()),
        accepted_languages=("español",),
    )


# Ronda 2: frames de telemetría, iframes ocultos, fail-closed, aviso `zero_cards`
# y registro sin URLs de frames (RF-07, RF-08, RF-09, RNF-02, RNF-04; escenarios
# 3, 5, 6 y 7). Los frames se leen por visibilidad en el adaptador; el dominio
# recibe solo los que cuentan.

_TELEMETRY_FRAMES = (
    "https://li.protechts.net/index.html?uc=scraping",
    "https://cs.ns1p.net/u.html?uc=scraping",
    "https://merchantpool1.linkedin.com/?uc=scraping",
    "https://www.google.com/recaptcha/enterprise/anchor?uc=scraping",
)
_HIDDEN_CHALLENGE = "https://www.linkedin.com/checkpoint/frame?session=oculto-42"
_FAIL_CLOSED_FRAME = "https://www.linkedin.com/jobs/ads/no-visitable"


class SpyFrameDouble(FrameDouble):
    """Frame que anota cada vez que el adaptador consulta su visibilidad."""

    def __init__(self, url: str, spy: list[str], **kwargs: Any) -> None:
        super().__init__(url, **kwargs)
        self._spy = spy

    def frame_element(self) -> ElementDouble:
        self._spy.append(self.url)
        return super().frame_element()


def _page_with_frames(*frames: FrameDouble, content: str = "") -> PageDouble:
    page = PageDouble(
        content=content or _cards_html((("4100000001", "Analista", "Datos"),)),
        url=_SEARCH_URL,
        title=_TITLE,
    )
    page.frames.extend(frames)
    return page


def test_los_cuatro_frames_de_telemetria_con_uc_scraping_no_frenan() -> None:
    # Escenario 3: telemetría con uc=scraping, visible o no, nunca frena ni llega
    # a la comprobación de visibilidad.
    consulted: list[str] = []
    page = _page_with_frames(
        *(SpyFrameDouble(url, consulted) for url in _TELEMETRY_FRAMES)
    )
    brake = BrakeDouble()

    cards = _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    assert [card.linkedin_id for card in cards] == ["4100000001"]
    assert consulted == []
    assert all(frames == () for frames in brake.frame_urls_calls)
    assert brake.observe_calls  # el freno sigue mirando la página


def test_telemetria_real_no_frena_ni_guarda_su_url_en_el_registro() -> None:
    page = _page_with_frames(*(FrameDouble(url) for url in _TELEMETRY_FRAMES))
    brake, blocker, writer = _real_brake()

    _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)
    brake.finish(result="completed")

    assert blocker.block_calls == []
    entry = writer.entries[0]
    assert entry.result == "completed"
    assert entry.signal_marker is None
    serialized = json.dumps(dataclasses.asdict(entry), default=str)
    for url in _TELEMETRY_FRAMES:
        assert url not in serialized
    assert "li.protechts.net" not in serialized


def test_iframe_de_desafio_visible_frena_con_origen_iframe() -> None:
    # Escenario 5 en el adaptador: el frame visible de desafío frena por iframe y
    # su URL (con sesión) no sale al registro ni a los errores.
    page = _page_with_frames(FrameDouble(_HIDDEN_CHALLENGE, visible=True))
    brake, blocker, writer = _real_brake()

    with pytest.raises(RiskDetectedError) as exc_info:
        _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    assert exc_info.value.signal is RiskSignal.CAPTCHA
    assert blocker.is_blocked
    entry = writer.entries[0]
    assert entry.result == "stopped_by_risk"
    assert entry.signal_origin is RiskOrigin.IFRAME
    assert entry.signal_marker == "/checkpoint"
    assert "oculto-42" not in str(exc_info.value)
    serialized = json.dumps(dataclasses.asdict(entry), default=str)
    assert "oculto-42" not in serialized
    assert "/checkpoint/frame" not in serialized


def test_iframe_de_desafio_oculto_no_llega_al_freno() -> None:
    # Escenario 6: un iframe con marcador de desafío pero no visible no frena ni
    # llega a `detect_risk`.
    consulted: list[str] = []
    page = _page_with_frames(
        SpyFrameDouble(_HIDDEN_CHALLENGE, consulted, visible=False)
    )
    brake = BrakeDouble()

    _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    assert set(consulted) == {_HIDDEN_CHALLENGE}  # sí se consulta su visibilidad
    assert all(frames == () for frames in brake.frame_urls_calls)
    assert len(brake.observe_calls) == 3


def test_frame_restante_no_visitable_sin_marcador_no_frena() -> None:
    # RNF-02: la visibilidad no se puede leer → cuenta como visible; pero sin
    # marcador de desafío no hay señal.
    page = _page_with_frames(
        FrameDouble(_FAIL_CLOSED_FRAME, visibility_error=True),
    )
    brake, blocker, writer = _real_brake()

    cards = _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    assert [card.linkedin_id for card in cards] == ["4100000001"]
    assert blocker.block_calls == []


def test_frame_restante_no_visitable_con_marcador_frena_por_fail_closed() -> None:
    # RNF-02 con marcador: visibilidad no comprobable → visible → frena.
    page = _page_with_frames(
        FrameDouble(_HIDDEN_CHALLENGE, visibility_error=True),
    )
    brake, blocker, writer = _real_brake()

    with pytest.raises(RiskDetectedError):
        _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    assert blocker.is_blocked
    assert writer.entries[0].signal_origin is RiskOrigin.IFRAME


def test_visible_challenge_frame_urls_omite_frames_no_visibles() -> None:
    # Escenario 6 (adaptador): solo los visibles no telemétricos llegan al freno.
    page = _page_with_frames(
        FrameDouble(_HIDDEN_CHALLENGE, visible=False),
        FrameDouble(_FAIL_CLOSED_FRAME, visibility_error=True),
        *(FrameDouble(url) for url in _TELEMETRY_FRAMES),
    )
    search = _search(page, sleeper=FakeSleeper())

    visible = search._visible_challenge_frame_urls()  # noqa: SLF001

    assert visible == (_FAIL_CLOSED_FRAME,)


def test_observe_no_recibe_contenido_de_la_pagina() -> None:
    # RF-08 / RNF-04: el freno solo mira URL, título y frames visibles.
    from job_helper.application.run_brake import RunBrake

    params = set(inspect.signature(RunBrake.observe).parameters) - {"self"}
    assert params == {"url", "title", "visible_frame_urls"}


def test_busqueda_sin_tarjetas_anade_zero_cards_solo_tras_estabilizar() -> None:
    # Escenario 7: sin tarjetas, el aviso sale después de esperar que desaparezca
    # «Actualizando tu búsqueda…» y de que el contador deje de cambiar.
    events: list[Event] = []
    page = PageDouble(
        content=_fixture("linkedin_jobs_empty.html"),
        url=_SEARCH_URL,
        events=events,
        counter_reads=("0 resultados",),
    )
    brake = BrakeDouble(events=events)

    _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    assert brake.notices == ["zero_cards"]
    notice_index = events.index(("notice", "zero_cards"))
    last_counter = max(
        index
        for index, event in enumerate(events)
        if event == ("ui", "inner_text", _RESULTS_COUNTER_SELECTOR)
    )
    wait_hidden = max(
        index
        for index, event in enumerate(events)
        if event == ("ui", "wait_for", f"text={_UPDATING_TEXT}")
    )
    assert wait_hidden < last_counter < notice_index


def test_zero_cards_no_se_repite_en_varias_busquedas_vacias() -> None:
    page = PageDouble(content="", url=_SEARCH_URL, counter_reads=("0 resultados",))
    brake, _, writer = _real_brake()
    search = _search(page, sleeper=FakeSleeper())

    search.collect_cards(_STEP, brake=brake)
    search.collect_cards(_step("otra consulta"), brake=brake)
    brake.finish(result="completed")

    assert writer.entries[0].notices == ("zero_cards",)


def test_con_tarjetas_no_hay_aviso_zero_cards() -> None:
    page = _page_with_frames()
    brake = BrakeDouble()

    _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)

    assert brake.notices == []


def test_actualizando_sin_fin_no_emite_zero_cards() -> None:
    page = PageDouble(
        content="",
        url=_SEARCH_URL,
        updating_forever=True,
        counter_reads=("0 resultados",),
    )
    brake = BrakeDouble()

    with pytest.raises(LinkedInSearchError):
        _search(page, sleeper=FakeSleeper()).collect_cards(
            _step("backend", posted_within="r86400"), brake=brake
        )

    assert brake.notices == []


def test_registro_con_frame_de_telemetria_no_guarda_url_ni_pid() -> None:
    # RNF-04: el registro lleva marcador y origen, nunca URLs de frames ni PID.
    page = _page_with_frames(*(FrameDouble(url) for url in _TELEMETRY_FRAMES))
    brake, _, writer = _real_brake()

    _search(page, sleeper=FakeSleeper()).collect_cards(_STEP, brake=brake)
    brake.finish(result="completed")

    serialized = json.dumps(dataclasses.asdict(writer.entries[0]), default=str)
    assert "pid" not in serialized.casefold()
    assert "protechts" not in serialized
    assert "uc=scraping" not in serialized

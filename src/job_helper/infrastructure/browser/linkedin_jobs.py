"""Adaptador para recolectar ofertas de LinkedIn: búsqueda, tarjetas y detalle.

Escribe la consulta en la caja de búsqueda y la ubicación en la caja de ubicación,
y hace clic en los filtros de ubicación y de fecha. Después extrae las tarjetas,
descarta con los criterios antes de abrir, abre el detalle de las aptas con freno
y pausas de lectura, y refiltra la oferta enriquecida. El detalle se abre por
navegación a la URL de la tarjeta, sin clics en los resultados. Desplaza con la
rueda del ratón, no con JavaScript inyectado, para no añadir señales de
automatización. No inicia sesión: el login lo hace la persona a mano.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from job_helper.application.progress import OfferOpenedCallback, ProgressCallback
from job_helper.application.run_brake import RunBrake
from job_helper.domain.criteria import Criteria
from job_helper.domain.deduplication import deduplicate_offers
from job_helper.domain.exclusion import exclude_offer
from job_helper.domain.human_pacer import (
    between_steps_delay,
    reading_delay,
    startup_delay,
)
from job_helper.domain.job_card import extract_job_cards
from job_helper.domain.job_offer import JobOffer
from job_helper.domain.offer_detail import extract_offer_detail
from job_helper.domain.risk_signal import is_telemetry_frame_url
from job_helper.domain.search_url import (
    DATE_LABELS,
    GEO_IDS,
    LINKEDIN_JOBS_SEARCH_URL,
    SearchSteps,
)
from job_helper.domain.volume_budget import (
    HARD_MAX_OFFERS_OPENED,
    HARD_MAX_PROFILES_VISITED,
    HARD_MAX_SEARCHES,
    VolumeBudget,
)
from job_helper.infrastructure.browser.sleep import sleep
from job_helper.shared.errors import DomainError, fail

_DEFAULT_WAIT_UNTIL: Final = "domcontentloaded"
_DEFAULT_TIMEOUT_MS: Final = 20_000

_QUERY_BOX: Final = (
    'input[data-testid="typeahead-input"][componentkey="jobSearchBox"]:visible, '
    'input[data-testid="typeahead-input"][componentkey="semanticSearchBox"]:visible'
)
_RESULTS_URL_GLOB: Final = "**/jobs/search-results/**"
_LOCATION_TRIGGER: Final = '[aria-label^="Ubicación "][role=button]:visible'
_LOCATION_BOX: Final = (
    '[componentkey="LocationTypeahead_TextEditor"][role=textbox]'
    '[aria-label="Ubicación"]:visible'
)
_LOCATION_OPTION: Final = 'a[href*="geoId="]:visible'
_ALL_FILTERS_BUTTON: Final = (
    'button[componentkey="SearchResults_AllFiltersButton"]:visible'
)
_SHOW_RESULTS_LINK: Final = "Mostrar resultados"
_RESULTS_COUNTER: Final = 'div[componentkey="searchResultsHeaderComponent"]'
_UPDATING_TEXT: Final = "Actualizando tu búsqueda…"
_UPDATING_TIMEOUT_MS: Final = 30_000
_STABILITY_ATTEMPTS: Final = 20
_STABILITY_INTERVAL_SECONDS: Final = 1.0


class LinkedInSearchError(Exception):
    """Error técnico de una búsqueda en LinkedIn. No activa el freno.

    El mensaje no incluye la consulta, la ubicación ni detalles de la página; la
    causa original viaja en `__cause__`.
    """


class LinkedInJobSearch:
    """Recolecta ofertas de LinkedIn sobre una página Playwright.

    Escribe en la caja de búsqueda y en la de ubicación, y hace clic en los filtros
    de ubicación y de fecha. No inicia sesión ni hace clic en los resultados.
    """

    def __init__(
        self,
        page: Any,
        *,
        sleeper: Callable[[float], None] = sleep,
        scroll_steps: int = 3,
        scroll_pixels: int = 800,
        wait_until: str = _DEFAULT_WAIT_UNTIL,
        timeout_ms: int = _DEFAULT_TIMEOUT_MS,
        progress: ProgressCallback | None = None,
    ) -> None:
        self._page = page
        self._sleeper = sleeper
        self._scroll_steps = scroll_steps
        self._scroll_pixels = scroll_pixels
        self._wait_until = wait_until
        self._timeout_ms = timeout_ms
        self._progress = progress

    def _observe(self, brake: RunBrake) -> None:
        """Comprueba el freno con la URL, el título y los frames visibles de desafío.

        Las URLs de los frames solo viven en memoria durante la observación: no
        se guardan en el registro, en los errores ni en ningún log.
        """
        brake.observe(
            url=str(self._page.url),
            title=self._page.title(),
            visible_frame_urls=self._visible_challenge_frame_urls(),
        )

    def _visible_challenge_frame_urls(self) -> tuple[str, ...]:
        """Devuelve las URLs de los frames visibles que no son de telemetría.

        Los frames de telemetría conocida se descartan por URL antes de consultar
        su visibilidad. Si la visibilidad de un frame restante no se puede leer,
        cuenta como visible (RNF-02).
        """
        main_frame = self._page.main_frame
        visible: list[str] = []
        for frame in self._page.frames:
            if frame is main_frame:
                continue
            frame_url = str(frame.url)
            if is_telemetry_frame_url(frame_url):
                continue
            if _frame_is_visible(frame):
                visible.append(frame_url)
        return tuple(visible)

    def collect_cards(
        self, steps: SearchSteps, *, brake: RunBrake
    ) -> tuple[JobOffer, ...]:
        """Ejecuta un paso de búsqueda y extrae sus tarjetas sin escribir en la oferta.

        Abre la página base sin parámetros, comprueba el freno, escribe la consulta,
        elige ubicación y fecha en los filtros, espera a que los resultados estén
        estables, desplaza con la rueda y extrae. No construye ninguna URL con
        parámetros.
        """
        self._page.goto(
            LINKEDIN_JOBS_SEARCH_URL,
            wait_until=self._wait_until,
            timeout=self._timeout_ms,
        )
        self._page.wait_for_load_state(self._wait_until, timeout=self._timeout_ms)
        self._observe(brake)

        self._sleeper(startup_delay())
        self._run_search(steps)

        self._page.wait_for_load_state(self._wait_until, timeout=self._timeout_ms)
        first_text = self._page.content()
        self._observe(brake)

        for _ in range(self._scroll_steps):
            self._page.mouse.wheel(0, self._scroll_pixels)
            self._sleeper(between_steps_delay())

        self._page.wait_for_load_state(self._wait_until, timeout=self._timeout_ms)
        self._observe(brake)
        # Algunas tarjetas aparecen solo después del desplazamiento.
        text = self._page.content()
        self._sleeper(reading_delay(text))
        cards = extract_job_cards(first_text + text)
        if not cards:
            # Espera la estabilización: tras aplicar la fecha hay 0 tarjetas
            # durante 10 a 15 s, mientras LinkedIn muestra el aviso de actualización.
            self._wait_until_stable()
            brake.notice("zero_cards")
        return cards

    def _run_search(self, steps: SearchSteps) -> None:
        """Escribe la consulta y aplica los filtros. Los fallos son técnicos."""
        try:
            self._type_query(steps.query)
            if steps.location is not None:
                self._pick_location(steps.location)
            if steps.posted_within:
                self._pick_date(steps.posted_within)
            self._wait_until_stable()
        except DomainError:
            raise
        except Exception as exc:
            raise LinkedInSearchError(
                "No se pudo completar la búsqueda en LinkedIn."
            ) from exc

    def _type_query(self, query: str) -> None:
        box = self._page.locator(_QUERY_BOX).first
        box.fill(query, timeout=self._timeout_ms)
        box.press("Enter", timeout=self._timeout_ms)
        self._page.wait_for_url(
            _RESULTS_URL_GLOB,
            wait_until=self._wait_until,
            timeout=self._timeout_ms,
        )

    def _pick_location(self, location: str) -> None:
        """Elige la ubicación sugerida si su `geoId` coincide con el mapa."""
        expected = GEO_IDS.get(location)
        if expected is None:
            fail("search.location", "unknown_location")
        self._page.locator(_LOCATION_TRIGGER).first.click(timeout=self._timeout_ms)
        box = self._page.locator(_LOCATION_BOX).first
        box.fill(location, timeout=self._timeout_ms)
        option = self._page.locator(_LOCATION_OPTION).first
        option.wait_for(state="visible", timeout=self._timeout_ms)
        if _geo_id(option.get_attribute("href")) != expected:
            fail("search.location", "geo_mismatch")
        option.click(timeout=self._timeout_ms)

    def _pick_date(self, posted_within: str) -> None:
        """Aplica la fecha por «Todos los filtros», no por el desplegable rápido."""
        label = DATE_LABELS.get(posted_within)
        if label is None:
            fail("search.posted_within", "invalid_posted_within")
        self._page.locator(_ALL_FILTERS_BUTTON).first.click(timeout=self._timeout_ms)
        # LinkedIn oculta el input del radio (caja 0x0, opacity 0) y deja su
        # label como elemento clicable. Si el input sigue visible, se usa él.
        radio = self._page.locator(
            f'input[type=radio][aria-label="{label}"]:visible, '
            f'input[type=radio][aria-label="{label}"] + label'
        ).first
        radio.click(timeout=self._timeout_ms)
        self._page.locator("aside").get_by_role(
            "link", name=_SHOW_RESULTS_LINK, exact=True
        ).first.click(timeout=self._timeout_ms)

    def _wait_until_stable(self) -> None:
        """Espera a que los resultados dejen de actualizarse antes de contar.

        Primero da un intervalo para que LinkedIn muestre el aviso de actualización,
        luego espera a que desaparezca y a que el contador no cambie entre dos
        lecturas. Si el plazo se agota, falla sin contar tarjetas (CB-08).
        """
        self._sleeper(_STABILITY_INTERVAL_SECONDS)
        last: str | None = None
        for _ in range(_STABILITY_ATTEMPTS):
            self._page.get_by_text(_UPDATING_TEXT).first.wait_for(
                state="hidden", timeout=_UPDATING_TIMEOUT_MS
            )
            current = self._counter_text()
            if current == last:
                return
            last = current
            self._sleeper(_STABILITY_INTERVAL_SECONDS)
        raise LinkedInSearchError("Los resultados de LinkedIn no se estabilizaron.")

    def _counter_text(self) -> str:
        counter = self._page.locator(_RESULTS_COUNTER)
        if counter.count() == 0:
            return ""
        return str(counter.first.inner_text(timeout=self._timeout_ms))

    def open_offer(self, card: JobOffer, *, brake: RunBrake) -> JobOffer:
        """Abre el detalle de la tarjeta por su URL y enriquece la oferta.

        Navega a `card.url`, espera la carga, comprueba el freno con la URL, el
        título, el contenido y los frames reales de la página, duerme
        `reading_delay`, desplaza con la rueda, espera la carga y comprueba el
        freno otra vez con el contenido y los frames frescos. La extracción usa
        el HTML de la primera lectura; la segunda solo alimenta la detección. No
        toca el presupuesto: quien cuenta las aperturas es el flujo de recolección.
        """
        self._page.goto(card.url, wait_until=self._wait_until, timeout=self._timeout_ms)
        self._page.wait_for_load_state(self._wait_until, timeout=self._timeout_ms)
        text = self._page.content()
        self._observe(brake)

        self._sleeper(reading_delay(text))
        self._page.mouse.wheel(0, self._scroll_pixels)
        self._page.wait_for_load_state(self._wait_until, timeout=self._timeout_ms)
        self._observe(brake)
        detail = extract_offer_detail(text)
        return card.model_copy(
            update={
                "description": detail.description,
                "hiring_contact": detail.hiring_contact,
                "company_trust_signals": detail.company_trust_signals,
                "company_size": detail.company_size,
            }
        )

    def collect_offers(
        self,
        steps: Iterable[SearchSteps],
        *,
        criteria: Criteria,
        seen_ids: frozenset[str],
        brake: RunBrake,
        budget: VolumeBudget,
        on_opened: OfferOpenedCallback | None = None,
    ) -> tuple[tuple[JobOffer, ...], VolumeBudget]:
        """Abre el detalle de las tarjetas aptas y devuelve ofertas y presupuesto.

        Deduplica contra `seen_ids` sin mutarlo, descarta antes de abrir con
        `exclude_offer`, cuenta `record_offer_opened` solo por apertura real y
        refiltra la oferta enriquecida: la descartada por el segundo filtro
        conserva consumida su apertura. `RiskDetectedError`, `RunBlockedError`
        y los errores técnicos de la página se propagan sin silenciarse.
        """
        effective_budget = _clamped_budget(budget)
        cards: list[JobOffer] = []
        steps = tuple(steps)
        search_total = min(len(steps), effective_budget.max_searches)
        self._report_progress("Búsquedas", 0, search_total)

        for step in steps:
            if effective_budget.search_limit_reached():
                break
            cards.extend(self.collect_cards(step, brake=brake))
            effective_budget = effective_budget.record_search()
            self._report_progress("Búsquedas", effective_budget.searches, search_total)

        emitted: list[JobOffer] = []
        self._report_progress("Ofertas abiertas", 0, effective_budget.max_offers_opened)
        for candidate in deduplicate_offers(cards, seen_ids):
            if effective_budget.offer_limit_reached():
                break
            if exclude_offer(candidate, criteria).discarded:
                continue
            offer = self.open_offer(candidate, brake=brake)
            effective_budget = effective_budget.record_offer_opened()
            self._report_progress(
                "Ofertas abiertas",
                effective_budget.offers_opened,
                effective_budget.max_offers_opened,
            )
            discarded = exclude_offer(offer, criteria).discarded
            if on_opened is not None:
                # La vista previa cuenta aperturas reales, incluso las descartadas.
                on_opened(None if discarded else offer, effective_budget.offers_opened)
            if discarded:
                continue
            emitted.append(offer)

        return tuple(emitted), effective_budget

    def _report_progress(self, stage: str, done: int, total: int) -> None:
        if self._progress is not None:
            self._progress(stage, done, total)


def _frame_is_visible(frame: Any) -> bool:
    """Indica si el elemento del frame se ve. Ante un fallo, cuenta como visible."""
    try:
        element = frame.frame_element()
        return bool(element.is_visible())
    except Exception:
        return True


def _geo_id(href: str | None) -> str | None:
    if href is None:
        return None
    values = parse_qs(urlsplit(href).query).get("geoId")
    return values[0] if values else None


def _clamped_budget(budget: VolumeBudget) -> VolumeBudget:
    return budget.model_copy(
        update={
            "max_searches": _clamp(budget.max_searches, HARD_MAX_SEARCHES),
            "max_offers_opened": _clamp(
                budget.max_offers_opened, HARD_MAX_OFFERS_OPENED
            ),
            "max_profiles_visited": _clamp(
                budget.max_profiles_visited, HARD_MAX_PROFILES_VISITED
            ),
        }
    )


def _clamp(value: int, hard_max: int) -> int:
    return min(max(value, 0), hard_max)

"""Caso de uso: lista diaria de ofertas que mejor encajan con el perfil."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from job_helper.application.criteria_source import CriteriaSource
from job_helper.application.offer_source import OfferSource
from job_helper.application.offer_state_store import OfferStateStore
from job_helper.application.profile_source import ProfileSource
from job_helper.application.progress import ProgressCallback, SnapshotCallback
from job_helper.application.run_brake import RunBrake
from job_helper.application.semantic_memory import OfferMemory, SemanticMemory
from job_helper.domain.criteria import Criteria
from job_helper.domain.fit_score import score_offer
from job_helper.domain.job_offer import JobOffer
from job_helper.domain.offer_state import OfferState
from job_helper.domain.profile_terms import ProfileTerms, parse_profile_terms
from job_helper.domain.search_url import build_search_steps
from job_helper.domain.shortlist import ScoredOffer, Shortlist, select_shortlist
from job_helper.domain.volume_budget import volume_budget


@dataclass(frozen=True, slots=True)
class BuildDailyShortlistCommand:
    """Sin campos: la ejecución depende solo de los puertos y de los criterios."""


EARLY_RESULTS_AFTER_OPENED = 5


def build_daily_shortlist(
    *,
    profile: ProfileSource,
    criteria: CriteriaSource,
    offers: OfferSource,
    states: OfferStateStore,
    memory: SemanticMemory,
    new_brake: Callable[[], RunBrake],
    progress: ProgressCallback | None = None,
    on_snapshot: SnapshotCallback | None = None,
) -> Callable[[BuildDailyShortlistCommand], Shortlist]:
    def execute(command: BuildDailyShortlistCommand) -> Shortlist:
        loaded_criteria = criteria.load()
        profile_text = profile.load()
        steps = build_search_steps(loaded_criteria)

        brake = new_brake()
        brake.start(limits=loaded_criteria.limits)

        seen_ids = states.load_known_ids()
        budget = volume_budget(loaded_criteria.limits)

        terms = parse_profile_terms(profile_text)
        preview_scores: list[ScoredOffer] = []

        def opened(offer: JobOffer | None, count: int) -> None:
            if offer is not None:
                preview_scores.append(_score(offer, terms, loaded_criteria))
            if on_snapshot is not None and count >= EARLY_RESULTS_AFTER_OPENED:
                # Cada vista previa es inmutable y mantiene el orden que ve la persona.
                on_snapshot(
                    select_shortlist(preview_scores, loaded_criteria.limits), count
                )

        collected, _ = offers.collect_offers(
            steps,
            criteria=loaded_criteria,
            seen_ids=seen_ids,
            brake=brake,
            budget=budget,
            on_opened=opened if on_snapshot is not None else None,
        )

        scored = (
            tuple(preview_scores)
            if on_snapshot is not None
            else tuple(_score(offer, terms, loaded_criteria) for offer in collected)
        )

        memory_total = len(collected) + 1
        if progress is not None:
            progress("Guardando memoria", 0, memory_total)
        memory.remember_profile(profile_text)
        if progress is not None:
            progress("Guardando memoria", 1, memory_total)
        for index, (offer, entry) in enumerate(zip(collected, scored, strict=True), 2):
            memory.remember_offer(
                OfferMemory(
                    linkedin_id=offer.linkedin_id,
                    title=offer.title,
                    company=offer.company,
                    url=offer.url,
                    description=offer.description,
                    total=entry.fit.total,
                )
            )
            states.mark_state(offer.linkedin_id, OfferState.VISTO)
            if progress is not None:
                progress("Guardando memoria", index, memory_total)

        brake.finish(result="completed")
        return select_shortlist(scored, loaded_criteria.limits)

    return execute


def _score(offer: JobOffer, terms: ProfileTerms, criteria: Criteria) -> ScoredOffer:
    return ScoredOffer(
        linkedin_id=offer.linkedin_id,
        title=offer.title,
        company=offer.company,
        modality=offer.modality,
        url=offer.url,
        location=offer.location,
        company_trust_signals=offer.company_trust_signals,
        company_size=offer.company_size,
        fit=score_offer(offer, terms, criteria),
        description=offer.description,
    )

"""Caso de uso: lista diaria de ofertas que mejor encajan con el perfil."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from job_helper.application.criteria_source import CriteriaSource
from job_helper.application.offer_source import OfferSource
from job_helper.application.offer_state_store import OfferStateStore
from job_helper.application.profile_source import ProfileSource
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


def build_daily_shortlist(
    *,
    profile: ProfileSource,
    criteria: CriteriaSource,
    offers: OfferSource,
    states: OfferStateStore,
    memory: SemanticMemory,
    new_brake: Callable[[], RunBrake],
) -> Callable[[BuildDailyShortlistCommand], Shortlist]:
    def execute(command: BuildDailyShortlistCommand) -> Shortlist:
        loaded_criteria = criteria.load()
        profile_text = profile.load()
        steps = build_search_steps(loaded_criteria)

        brake = new_brake()
        brake.start(limits=loaded_criteria.limits)

        seen_ids = states.load_known_ids()
        budget = volume_budget(loaded_criteria.limits)

        collected, _ = offers.collect_offers(
            steps,
            criteria=loaded_criteria,
            seen_ids=seen_ids,
            brake=brake,
            budget=budget,
        )

        terms = parse_profile_terms(profile_text)
        scored = tuple(_score(offer, terms, loaded_criteria) for offer in collected)

        memory.remember_profile(profile_text)
        for offer, entry in zip(collected, scored, strict=True):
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

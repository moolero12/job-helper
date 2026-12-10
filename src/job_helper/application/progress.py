"""Avisos de avance para las tareas largas, sin dependencia de Jupyter."""

from __future__ import annotations

from collections.abc import Callable

from job_helper.domain.job_offer import JobOffer
from job_helper.domain.shortlist import Shortlist

ProgressCallback = Callable[[str, int, int], None]
OfferOpenedCallback = Callable[[JobOffer | None, int], None]
SnapshotCallback = Callable[[Shortlist, int], None]

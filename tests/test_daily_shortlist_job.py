"""La búsqueda en segundo plano publica una lista utilizable antes de terminar."""

from __future__ import annotations

from pathlib import Path
from threading import Event

from job_helper.bootstrap import daily_shortlist_job
from job_helper.bootstrap.list_daily_shortlist import DailyShortlistError
from job_helper.domain.shortlist import Shortlist


def _job(*, on_finished=None) -> daily_shortlist_job.DailyShortlistJob:
    return daily_shortlist_job.DailyShortlistJob(
        environ={},
        profile_path=Path("profile.md"),
        criteria_path=Path("criteria.yaml"),
        data_dir=Path("data"),
        progress=None,
        on_finished=on_finished,
    )


def test_job_publishes_preview_while_search_continues(monkeypatch) -> None:
    ready = Event()
    release = Event()
    finished = Event()
    preview = Shortlist(offers=())
    final = Shortlist(offers=())

    def search(**kwargs):
        kwargs["progress"]("Ofertas abiertas", 5, 15)
        kwargs["on_snapshot"](preview, 5)
        ready.set()
        assert release.wait(3)
        kwargs["on_snapshot"](final, 15)
        return final

    monkeypatch.setattr(daily_shortlist_job, "list_daily_shortlist", search)
    job = _job(on_finished=lambda **_: finished.set())
    job.start()
    assert ready.wait(3)
    state = job.snapshot()
    assert state.shortlist is preview
    assert state.opened == 5
    assert state.complete is False

    release.set()
    assert finished.wait(3)
    state = job.snapshot()
    assert state.shortlist is final
    assert state.complete is True
    assert state.error is None


def test_job_hides_partial_list_if_background_search_fails(monkeypatch) -> None:
    finished = Event()
    preview = Shortlist(offers=())

    def search(**kwargs):
        kwargs["on_snapshot"](preview, 5)
        raise DailyShortlistError("LinkedIn pidió verificación.")

    monkeypatch.setattr(daily_shortlist_job, "list_daily_shortlist", search)
    job = _job(on_finished=lambda **_: finished.set())
    job.start()
    assert finished.wait(3)
    state = job.snapshot()
    assert state.shortlist is None
    assert state.complete is True
    assert state.error == "LinkedIn pidió verificación."

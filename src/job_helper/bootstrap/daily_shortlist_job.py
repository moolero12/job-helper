"""Ejecuta la búsqueda en segundo plano y publica listas estables para Jupyter."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread

from job_helper.application.progress import ProgressCallback
from job_helper.bootstrap.list_daily_shortlist import (
    DailyShortlistError,
    list_daily_shortlist,
)
from job_helper.domain.shortlist import Shortlist

_GENERIC_ERROR = (
    "No se pudo listar las ofertas por un error técnico. "
    "Revisa la configuración local y vuelve a intentarlo."
)


@dataclass(frozen=True, slots=True)
class DailyShortlistJobState:
    shortlist: Shortlist | None
    opened: int
    complete: bool
    error: str | None


class DailyShortlistJob:
    """Guarda una copia de las mejores ofertas tras cinco aperturas."""

    def __init__(
        self,
        *,
        environ: Mapping[str, str],
        profile_path: Path,
        criteria_path: Path,
        data_dir: Path,
        progress: ProgressCallback | None,
        on_finished: Callable[..., None] | None,
    ) -> None:
        self._environ = dict(environ)
        self._profile_path = profile_path
        self._criteria_path = criteria_path
        self._data_dir = data_dir
        self._progress = progress
        self._on_finished = on_finished
        self._lock = Lock()
        self._state = DailyShortlistJobState(None, 0, False, None)
        self._thread = Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def snapshot(self) -> DailyShortlistJobState:
        """Devuelve un estado coherente; la lista incluida no cambia después."""
        with self._lock:
            return self._state

    def _report(self, stage: str, done: int, total: int) -> None:
        if stage == "Ofertas abiertas":
            with self._lock:
                previous = self._state
                self._state = DailyShortlistJobState(
                    previous.shortlist, done, previous.complete, previous.error
                )
        if self._progress is not None:
            try:
                self._progress(stage, done, total)
            except Exception:
                # La interfaz visual nunca interrumpe una búsqueda válida.
                pass

    def _publish(self, shortlist: Shortlist, opened: int) -> None:
        with self._lock:
            self._state = DailyShortlistJobState(shortlist, opened, False, None)

    def _run(self) -> None:
        failed = True
        try:
            result = list_daily_shortlist(
                environ=self._environ,
                profile_path=self._profile_path,
                criteria_path=self._criteria_path,
                data_dir=self._data_dir,
                progress=self._report,
                on_snapshot=self._publish,
            )
        except DailyShortlistError as error:
            with self._lock:
                self._state = DailyShortlistJobState(
                    None, self._state.opened, True, error.message
                )
        except Exception:
            with self._lock:
                self._state = DailyShortlistJobState(
                    None, self._state.opened, True, _GENERIC_ERROR
                )
        else:
            with self._lock:
                self._state = DailyShortlistJobState(
                    result, self._state.opened, True, None
                )
            failed = False
        finally:
            if self._on_finished is not None:
                try:
                    self._on_finished(failed=failed)
                except Exception:
                    pass


_active_lock = Lock()
_active_job: DailyShortlistJob | None = None


def start_daily_shortlist(
    *,
    environ: Mapping[str, str],
    profile_path: Path,
    criteria_path: Path,
    data_dir: Path,
    progress: ProgressCallback | None = None,
    on_finished: Callable[..., None] | None = None,
) -> DailyShortlistJob:
    """Arranca una sola búsqueda por kernel para no duplicar Chrome ni estados."""
    global _active_job
    with _active_lock:
        if _active_job is not None and not _active_job.snapshot().complete:
            raise DailyShortlistError("Ya hay una búsqueda en curso en este notebook.")
        job = DailyShortlistJob(
            environ=environ,
            profile_path=profile_path,
            criteria_path=criteria_path,
            data_dir=data_dir,
            progress=progress,
            on_finished=on_finished,
        )
        _active_job = job
    job.start()
    return job

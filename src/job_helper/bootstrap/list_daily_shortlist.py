"""Composición de la shortlist diaria y del primer login para el notebook.

`list_daily_shortlist` valida la configuración de OpenCode, conecta con el Chrome
que la persona abrió con el script de `open_chrome`, ejecuta el caso de uso y
cierra la sesión, también cuando algo falla.
`first_login` abre Chrome con el perfil dedicado para iniciar sesión a mano.
Ninguno lee `.env` ni el entorno: los ajustes de OpenCode llegan por parámetro.
Los errores conocidos llegan como `DailyShortlistError` con su mensaje;
cualquier otro se sustituye por un texto genérico fijo, sin la causa ni valores
internos.
"""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from job_helper.application.browser_session import BrowserSessionError
from job_helper.application.build_daily_shortlist import BuildDailyShortlistCommand
from job_helper.application.progress import ProgressCallback, SnapshotCallback
from job_helper.application.run_brake import RiskDetectedError, RunBlockedError
from job_helper.bootstrap.daily_shortlist import build_daily_shortlist_service
from job_helper.domain.shortlist import Shortlist
from job_helper.infrastructure.ai.semantic_memory import AiSettings, AiSettingsError
from job_helper.infrastructure.browser.chrome_session import ChromeSession
from job_helper.infrastructure.storage.criteria import CriteriaLoadError
from job_helper.infrastructure.storage.profile import ProfileLoadError
from job_helper.shared.errors import DomainError

_GENERIC_MESSAGE = (
    "No se pudo listar las ofertas por un error técnico. "
    "Revisa la configuración local y vuelve a intentarlo."
)

_RISK_RECOVERY_TEXT = (
    " La verificación puede ser invisible y servirse en un iframe: "
    "resuélvela en la ventana de Chrome que sigue abierta. "
    "Después cierra Chrome, borra data/run-block y vuelve a ejecutar la celda."
)

_KNOWN_ERRORS: tuple[type[Exception], ...] = (
    DomainError,
    RunBlockedError,
    RiskDetectedError,
    ProfileLoadError,
    CriteriaLoadError,
    AiSettingsError,
    BrowserSessionError,
)


class DailyShortlistError(Exception):
    """Error que el notebook muestra tal cual: `message` es seguro para mostrar."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


def list_daily_shortlist(
    *,
    environ: Mapping[str, str],
    profile_path: Path,
    criteria_path: Path,
    data_dir: Path,
    progress: ProgressCallback | None = None,
    on_snapshot: SnapshotCallback | None = None,
) -> Shortlist:
    """Ejecuta la shortlist diaria con Chrome y devuelve la lista de ofertas.

    La configuración de OpenCode se valida antes de conectar con Chrome. La
    sesión se cierra siempre que se abrió, salvo ante una señal de riesgo:
    entonces Chrome queda abierto para que la persona resuelva la verificación. Un error
    conocido sale con su mensaje; uno técnico sale con `_GENERIC_MESSAGE`, sin
    `__cause__` que muestre detalles.

    El trabajo con Chrome corre en un hilo propio: la API síncrona de
    Playwright rechaza arrancar si el hilo tiene un loop de asyncio activo,
    como ocurre en el kernel de Jupyter. El hilo no hereda ese loop.
    """
    try:
        ai = AiSettings.from_env(environ)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                _run_with_chrome,
                ai=ai,
                profile_path=profile_path,
                criteria_path=criteria_path,
                data_dir=data_dir,
                progress=progress,
                on_snapshot=on_snapshot,
            )
            return future.result()
    except RiskDetectedError as error:
        raise DailyShortlistError(str(error) + _RISK_RECOVERY_TEXT) from error
    except _KNOWN_ERRORS as error:
        raise DailyShortlistError(str(error)) from error
    except Exception as error:
        raise DailyShortlistError(_GENERIC_MESSAGE) from error


def _run_with_chrome(
    *,
    ai: AiSettings,
    profile_path: Path,
    criteria_path: Path,
    data_dir: Path,
    progress: ProgressCallback | None = None,
    on_snapshot: SnapshotCallback | None = None,
) -> Shortlist:
    """Conecta con Chrome, ejecuta el caso de uso y corta la sesión.

    Ante una señal de riesgo deja Chrome abierto en la página de la señal; en
    cualquier otro caso, corta la conexión.
    """
    session = ChromeSession()
    keep_open = False
    try:
        session.connect()
        page = session.new_page()
        daily = build_daily_shortlist_service(
            page=page,
            profile_path=profile_path,
            criteria_path=criteria_path,
            data_dir=data_dir,
            ai=ai,
            progress=progress,
            on_snapshot=on_snapshot,
        )
        return daily(BuildDailyShortlistCommand())
    except RiskDetectedError:
        keep_open = True
        raise
    finally:
        if keep_open:
            session.keep_open()
        else:
            session.close()


def first_login() -> None:
    """Abre Chrome con el perfil dedicado para iniciar sesión en LinkedIn a mano.

    Espera a que la persona cierre Chrome. No usa la API síncrona de
    Playwright, así que puede llamarse desde el kernel de Jupyter.
    """
    try:
        ChromeSession().first_login()
    except _KNOWN_ERRORS as error:
        raise DailyShortlistError(str(error)) from error
    except Exception as error:
        raise DailyShortlistError(_GENERIC_MESSAGE) from error

"""Trabajos de fondo de knowledge: un solo ciclo, lanzado desde el lifespan de
main.py, que cada minuto revisa la lista de trabajos (`default_jobs`).

- Cada minuto: recordatorios del calendario y de tareas, avisos de SLA de tickets.
- Diarios, la primera vez que el reloj pasa su hora (si el server arranca más
  tarde, corren en ese momento): limpieza de mensajes y bitácoras, y la
  generación de tareas recurrentes. Cada uno se protege con su propio candado
  diario en Valkey, así que varias instancias o un reinicio no lo repiten.

Cada trabajo corre en un hilo aparte (no bloquea el event loop) y nunca dos
veces a la vez; si falla, se registra y lo demás sigue. Para agregar uno: una
función sin argumentos que devuelva lo que vale la pena registrar, y su `Job`.
"""
import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

logger = logging.getLogger(__name__)

TICK_SECONDS = 60


@dataclass
class Job:
    name: str
    run: Callable[[], Any]
    # Diario a esta hora del `clock` (UTC o local); None = cada minuto.
    hour: int | None = None
    clock: Callable[[], datetime] = datetime.utcnow
    last_day: date | None = field(default=None, repr=False)
    running: bool = field(default=False, repr=False)

    def due(self) -> bool:
        if self.running:
            return False
        if self.hour is None:
            return True
        now = self.clock()
        return now.hour >= self.hour and self.last_day != now.date()


def default_jobs() -> list[Job]:
    from app.calendar.reminders import run_reminders
    from app.config import settings
    from app.messaging.cleanup import run_cleanup, run_recurring_generation
    from app.tasks.recurring import local_now
    from app.tickets.sla_alerts import run_sla_alerts

    return [
        Job("recordatorios", run_reminders),
        Job("avisos de SLA de tickets", run_sla_alerts),
        Job("limpieza diaria", run_cleanup, hour=settings.cleanup_hour_utc, clock=datetime.utcnow),
        Job("tareas recurrentes", run_recurring_generation, hour=settings.recurring_hour_local, clock=local_now),
    ]


def _worth_logging(result) -> bool:
    if isinstance(result, dict):
        return any(result.values())
    if isinstance(result, (tuple, list)):
        return any(result)
    return bool(result)


async def _run(job: Job) -> None:
    started = time.monotonic()
    try:
        result = await asyncio.to_thread(job.run)
        if _worth_logging(result):
            logger.info("%s: %s (%.1fs)", job.name, result, time.monotonic() - started)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("%s falló (%.1fs)", job.name, time.monotonic() - started)
    finally:
        job.running = False


async def run_forever(jobs: list[Job]) -> None:
    """Revisa los trabajos cada TICK_SECONDS. Never raises out."""
    tasks: set[asyncio.Task] = set()
    try:
        while True:
            for job in jobs:
                try:
                    if not job.due():
                        continue
                    job.running = True
                    if job.hour is not None:
                        job.last_day = job.clock().date()
                except Exception:
                    logger.exception("%s: no se pudo revisar si toca", job.name)
                    continue
                task = asyncio.create_task(_run(job))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
            await asyncio.sleep(TICK_SECONDS)
    finally:
        for task in tasks:
            task.cancel()

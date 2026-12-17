"""In-process asyncio background scheduler for SLA breach and 7-day auto-close sweeps."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
import logging
import threading
from typing import Any

from fastapi import FastAPI
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services import auth_service, sla_service, ticket_service

logger = logging.getLogger(__name__)

_sweep_execution_lock = threading.Lock()


@dataclass(frozen=True)
class SweepCycleReport:
    """Result summary for one background SLA breach, auto-close, and token-cleanup cycle."""

    skipped_due_to_overlap: bool
    sla_breaches_first_response: int = 0
    sla_breaches_resolution: int = 0
    sla_notifications_created: int = 0
    auto_closed_count: int = 0
    reset_tokens_cleaned: int = 0
    sla_error: str | None = None
    auto_close_error: str | None = None
    reset_cleanup_error: str | None = None


def run_sweep_cycle(
    session_factory: Callable[[], Session] = SessionLocal,
    *,
    now: datetime | None = None,
    batch_size: int = 100,
    execution_lock: threading.Lock | None = None,
) -> SweepCycleReport:
    """Execute SLA breach and expired-ticket sweeps in independent short-lived sessions.

    Prevents overlapping sweeps and isolates individual sweep failures so the periodic
    scheduler remains resilient.
    """
    lock = execution_lock or _sweep_execution_lock
    if not lock.acquire(blocking=False):
        logger.debug("Skipping background sweep tick because an earlier cycle is active.")
        return SweepCycleReport(skipped_due_to_overlap=True)

    try:
        sla_fr = 0
        sla_res = 0
        sla_notifs = 0
        auto_closed = 0
        reset_tokens_cleaned = 0
        sla_error: str | None = None
        auto_close_error: str | None = None
        reset_cleanup_error: str | None = None

        sla_db = session_factory()
        try:
            sla_result = sla_service.sweep_overdue_sla_breaches(
                sla_db,
                now=now,
                batch_size=batch_size,
            )
            sla_fr = sla_result.first_response_breaches
            sla_res = sla_result.resolution_breaches
            sla_notifs = sla_result.notifications_created
        except Exception as exc:
            sla_error = type(exc).__name__
            with suppress(Exception):
                sla_db.rollback()
            logger.error("SLA breach sweep failed (%s)", sla_error)
        finally:
            sla_db.close()

        close_db = session_factory()
        try:
            auto_closed = ticket_service.sweep_expired_resolved_tickets(
                close_db,
                now=now,
                batch_size=batch_size,
            )
        except Exception as exc:
            auto_close_error = type(exc).__name__
            with suppress(Exception):
                close_db.rollback()
            logger.error("Expired resolved-ticket auto-close sweep failed (%s)", auto_close_error)
        finally:
            close_db.close()

        cleanup_db = session_factory()
        try:
            reset_tokens_cleaned = auth_service.cleanup_password_reset_tokens(
                cleanup_db,
                now=now,
                batch_size=max(batch_size, 100),
            )
        except Exception as exc:
            reset_cleanup_error = type(exc).__name__
            with suppress(Exception):
                cleanup_db.rollback()
            logger.error("Password reset token cleanup sweep failed (%s)", reset_cleanup_error)
        finally:
            cleanup_db.close()

        return SweepCycleReport(
            skipped_due_to_overlap=False,
            sla_breaches_first_response=sla_fr,
            sla_breaches_resolution=sla_res,
            sla_notifications_created=sla_notifs,
            auto_closed_count=auto_closed,
            reset_tokens_cleaned=reset_tokens_cleaned,
            sla_error=sla_error,
            auto_close_error=auto_close_error,
            reset_cleanup_error=reset_cleanup_error,
        )
    finally:
        lock.release()


class BackgroundSweepScheduler:
    """Lifecycle-managed asyncio periodic runner for SLA breach and auto-close sweeps."""

    def __init__(
        self,
        *,
        interval_seconds: float = 60.0,
        session_factory: Callable[[], Session] = SessionLocal,
        batch_size: int = 100,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than zero.")
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1.")

        self.interval_seconds = float(interval_seconds)
        self.session_factory = session_factory
        self.batch_size = batch_size
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._execution_lock = threading.Lock()
        self.completed_ticks: int = 0
        self.error_ticks: int = 0
        self.last_report: SweepCycleReport | None = None

    @property
    def is_running(self) -> bool:
        """Return True while the background asyncio task is active."""
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Start the periodic asyncio task if not already running."""
        if self.is_running:
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(
            self._run_loop(),
            name="nectardesk-background-sweep",
        )

    async def stop(self) -> None:
        """Signal stop, cancel if pending, and cleanly await task termination."""
        task = self._task
        self._stop_event.set()
        if task is None:
            return
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        else:
            with suppress(asyncio.CancelledError):
                await task
        self._task = None

    def trigger_once(self, *, now: datetime | None = None) -> SweepCycleReport:
        """Execute one synchronous sweep cycle using this scheduler's non-overlapping lock."""
        report = run_sweep_cycle(
            self.session_factory,
            now=now,
            batch_size=self.batch_size,
            execution_lock=self._execution_lock,
        )
        self.last_report = report
        if not report.skipped_due_to_overlap:
            self.completed_ticks += 1
        if (
            report.sla_error is not None
            or report.auto_close_error is not None
            or report.reset_cleanup_error is not None
        ):
            self.error_ticks += 1
        return report

    async def _run_loop(self) -> None:
        """Periodically wait interval_seconds then run one sweep cycle until cancelled."""
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.interval_seconds,
                )
                break
            except TimeoutError:
                pass

            try:
                await asyncio.to_thread(self.trigger_once)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.error_ticks += 1
                logger.error("Unexpected background sweep loop failure (%s)", type(exc).__name__)


def start_scheduler(
    app: FastAPI,
    *,
    interval_seconds: float,
    session_factory: Callable[[], Session] = SessionLocal,
    batch_size: int = 100,
) -> BackgroundSweepScheduler:
    """Create, start, and register the BackgroundSweepScheduler on FastAPI app.state."""
    scheduler = BackgroundSweepScheduler(
        interval_seconds=interval_seconds,
        session_factory=session_factory,
        batch_size=batch_size,
    )
    scheduler.start()
    app.state.scheduler = scheduler
    return scheduler


async def stop_scheduler(
    app: FastAPI,
    scheduler: BackgroundSweepScheduler | None = None,
) -> None:
    """Stop the lifespan-owned BackgroundSweepScheduler and clear app.state if matching."""
    target = scheduler if scheduler is not None else getattr(app.state, "scheduler", None)
    if target is not None:
        await target.stop()
        if getattr(app.state, "scheduler", None) is target:
            app.state.scheduler = None

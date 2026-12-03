"""APScheduler registration for Twitch stream monitoring."""

import logging
from datetime import datetime

from app.twitch.monitor import monitor_twitch_streams

logger = logging.getLogger(__name__)


def _run_twitch_monitor(app):
    with app.app_context():
        try:
            result = monitor_twitch_streams()
            logger.info("Twitch監視を実行しました: %s", result)
        except Exception:
            logger.exception("Twitch監視ジョブに失敗しました。次回実行時に再試行します。")


def register_twitch_monitor_job(scheduler, app):
    """Run an immediate baseline check, then check every five minutes."""
    scheduler.add_job(
        func=_run_twitch_monitor,
        trigger="interval",
        seconds=300,
        job_id="twitch_stream_monitor",
        args=[app],
        next_run_time=datetime.now(),
        coalesce=True,
        max_instances=1,
    )

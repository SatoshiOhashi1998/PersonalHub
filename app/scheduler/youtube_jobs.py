"""APScheduler registration for YouTube stream monitoring."""

import logging
from datetime import datetime

from app.youtube.monitor import monitor_youtube_streams, prepare_youtube_monitor_startup

logger = logging.getLogger(__name__)


def _run_youtube_monitor(app):
    with app.app_context():
        try:
            result = monitor_youtube_streams()
            logger.info("YouTube監視を実行しました: %s", result)
        except Exception:
            logger.exception("YouTube監視ジョブに失敗しました。次回実行時に再試行します。")


def register_youtube_monitor_job(scheduler, app):
    """Establish a startup baseline, then poll every five minutes."""
    with app.app_context():
        prepare_youtube_monitor_startup()
    scheduler.add_job(
        func=_run_youtube_monitor,
        trigger="interval",
        seconds=300,
        job_id="youtube_stream_monitor",
        args=[app],
        next_run_time=datetime.now(),
        coalesce=True,
        max_instances=1,
    )

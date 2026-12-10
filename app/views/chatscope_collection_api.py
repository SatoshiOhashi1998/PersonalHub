"""ChatScopeからYouTube Live Chat Collectorを実行するAPI。"""

import os
import subprocess
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import request

from app.utils.api_response import success, error


_job_lock = threading.Lock()
_collection_job = None
DEFAULT_HISTORICAL_START_DATE = "2018-01-01"


def _youtube_db_path():
    """PersonalHubとCollectorが共有するYouTube DBの絶対パスを返す。"""
    configured = os.getenv("YOUTUBE_DB_PATH")
    if not configured:
        raise RuntimeError("YOUTUBE_DB_PATH must be configured.")

    path = Path(configured).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"YouTube DB was not found: {path}")
    return path


def _collector_dir():
    """Collectorのルートディレクトリを解決する。"""
    configured = os.getenv("YOUTUBE_LIVE_CHAT_COLLECTOR_DIR")
    if configured:
        root = Path(configured).expanduser().resolve()
    else:
        comments_db = os.getenv("COMMENTS_DB_PATH")
        if not comments_db:
            raise RuntimeError(
                "YOUTUBE_LIVE_CHAT_COLLECTOR_DIR or COMMENTS_DB_PATH must be configured."
            )
        # COMMENTS_DB_PATHは通常 <collector>/data/comments.db を指す。
        root = Path(comments_db).expanduser().resolve().parent.parent

    if not (root / "main.py").is_file():
        raise FileNotFoundError(
            f"youtube-live-chat-collector/main.py was not found: {root}"
        )
    return root


def _tail_log(path, max_bytes=24000, max_lines=160):
    if not path or not os.path.isfile(path):
        return []
    with open(path, "rb") as log_file:
        log_file.seek(0, os.SEEK_END)
        size = log_file.tell()
        log_file.seek(max(0, size - max_bytes))
        content = log_file.read().decode("utf-8", errors="replace")
    return content.splitlines()[-max_lines:]


def _job_snapshot():
    global _collection_job

    with _job_lock:
        if _collection_job is None:
            return {
                "status": "idle",
                "running": False,
                "command": None,
                "channel_id": None,
                "started_at": None,
                "finished_at": None,
                "exit_code": None,
                "log": [],
            }

        process = _collection_job["process"]
        exit_code = process.poll()
        if exit_code is None:
            status = "running"
            finished_at = None
        else:
            status = "succeeded" if exit_code == 0 else "failed"
            finished_at = _collection_job.get("finished_at")
            if finished_at is None:
                finished_at = datetime.now().astimezone().isoformat()
                _collection_job["finished_at"] = finished_at

        return {
            "status": status,
            "running": exit_code is None,
            "command": _collection_job["command"],
            "channel_id": _collection_job.get("channel_id"),
            "started_at": _collection_job["started_at"],
            "finished_at": finished_at,
            "exit_code": exit_code,
            "log": _tail_log(_collection_job["log_path"]),
        }


def register_chatscope_collection_routes(api_bp):
    """Collectorの起動・実行状態APIを登録する。"""

    @api_bp.route("/api/chatscope/collection/status", methods=["GET"])
    def get_chatscope_collection_status():
        try:
            return success(_job_snapshot())
        except Exception as exc:
            return error(str(exc), 500)

    @api_bp.route("/api/chatscope/collection/start", methods=["POST"])
    def start_chatscope_collection():
        global _collection_job

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            payload = {}
        command = payload.get("command")
        if command not in ("current", "historical"):
            return error("command must be current or historical", 400)

        args = [sys.executable, "main.py", command]
        channel_id = None
        if command == "historical":
            channel_id = payload.get("channel_id")
            if not isinstance(channel_id, str) or not channel_id.strip():
                return error("historicalではchannel_idが必要です。", 400)
            channel_id = channel_id.strip()

            start_date = payload.get("start_date") or DEFAULT_HISTORICAL_START_DATE
            end_date = payload.get("end_date")
            if end_date is None:
                end_date = (date.today() - timedelta(days=1)).isoformat()

            try:
                date.fromisoformat(start_date)
                date.fromisoformat(end_date)
            except (TypeError, ValueError):
                return error("日付は YYYY-MM-DD 形式で指定してください。", 400)
            if start_date > end_date:
                return error("開始日は終了日以前の日付を指定してください。", 400)

            args.extend([
                "--channel-id", channel_id,
                "--start-date", start_date,
                "--end-date", end_date,
            ])

        try:
            collector_dir = _collector_dir()
            youtube_db_path = _youtube_db_path()
            from myutils.youtube_api.youtube_db import YouTubeDB

            channels = YouTubeDB(db_path=str(youtube_db_path)).list_all_channels()
            if command == "historical" and not any(
                item.get("channel_id") == channel_id for item in channels
            ):
                return error("指定されたチャンネルはYouTube DBに登録されていません。", 400)
        except (RuntimeError, FileNotFoundError) as exc:
            return error(str(exc), 503)
        except Exception as exc:
            return error(f"YouTube DBを確認できませんでした: {exc}", 500)

        with _job_lock:
            if _collection_job is not None and _collection_job["process"].poll() is None:
                return error("Collectorはすでに実行中です。", 409)

            fd, log_path = tempfile.mkstemp(prefix="chatscope-collector-", suffix=".log")
            os.close(fd)
            try:
                process_env = os.environ.copy()
                process_env["PYTHONUNBUFFERED"] = "1"
                # Windowsの既定コードページに依存せず、Collectorの標準出力をUTF-8にする。
                process_env["PYTHONIOENCODING"] = "utf-8"
                process_env["PYTHONUTF8"] = "1"
                process_env["YOUTUBE_DB_PATH"] = str(youtube_db_path)
                with open(log_path, "w", encoding="utf-8") as log_file:
                    process = subprocess.Popen(
                        args,
                        cwd=str(collector_dir),
                        env=process_env,
                        stdout=log_file,
                        stderr=subprocess.STDOUT,
                        shell=False,
                    )
            except Exception as exc:
                try:
                    os.remove(log_path)
                except OSError:
                    pass
                return error(f"Collectorを起動できませんでした: {exc}", 500)

            _collection_job = {
                "process": process,
                "command": command,
                "channel_id": channel_id,
                "started_at": datetime.now().astimezone().isoformat(),
                "finished_at": None,
                "log_path": log_path,
            }

        return success(_job_snapshot(), status_code=202)

"""Flask routes for connecting a personal YouTube account and managing playlists."""

import os

from flask import Blueprint, redirect, request

from app.utils.api_response import error, success
from app.youtube.playlist_oauth import (
    YouTubeOAuthError,
    add_video_to_playlist,
    build_authorization_url,
    complete_authorization,
    disconnect,
    is_connected,
    list_playlists,
)


def register_youtube_playlist_routes(api_bp: Blueprint):
    @api_bp.route("/api/youtube/oauth/start", methods=["GET"])
    def start_youtube_oauth():
        try:
            return redirect(build_authorization_url(request.args.get("next")))
        except YouTubeOAuthError as exc:
            return error(str(exc), 500)

    @api_bp.route("/api/youtube/oauth/callback", methods=["GET"])
    def youtube_oauth_callback():
        frontend_origin = os.getenv(
            "YOUTUBE_OAUTH_FRONTEND_ORIGIN", "http://localhost:5000"
        ).rstrip("/")
        frontend_url = f"{frontend_origin}/react/MediaPlayer/"
        if request.args.get("error"):
            return redirect(f"{frontend_url}?youtube_oauth=error")
        code = request.args.get("code")
        state = request.args.get("state")
        if not code or not state:
            return redirect(f"{frontend_url}?youtube_oauth=error")
        try:
            next_url = complete_authorization(code, state)
            separator = "&" if "?" in next_url else "?"
            return redirect(f"{frontend_origin}{next_url}{separator}youtube_oauth=connected")
        except YouTubeOAuthError:
            return redirect(f"{frontend_url}?youtube_oauth=error")

    @api_bp.route("/api/youtube/oauth/status", methods=["GET"])
    def youtube_oauth_status():
        try:
            return success({"connected": is_connected()})
        except YouTubeOAuthError as exc:
            return error(str(exc), 500)

    @api_bp.route("/api/youtube/oauth/disconnect", methods=["POST"])
    def disconnect_youtube_oauth():
        try:
            disconnect()
            return success({"connected": False}, message="YouTubeアカウントの連携を解除しました。")
        except YouTubeOAuthError as exc:
            return error(str(exc), 500)

    @api_bp.route("/api/youtube/playlists", methods=["GET"])
    def get_youtube_playlists():
        try:
            return success(list_playlists())
        except YouTubeOAuthError as exc:
            return error(str(exc), 401 if "連携されていません" in str(exc) else 502)

    @api_bp.route("/api/youtube/playlists/<playlist_id>/videos", methods=["POST"])
    def insert_youtube_playlist_video(playlist_id):
        data = request.get_json(silent=True) or {}
        video_id = data.get("video_id")
        try:
            result = add_video_to_playlist(playlist_id, video_id)
            return success(result, message="プレイリストに動画を追加しました。")
        except ValueError as exc:
            return error(str(exc), 400)
        except YouTubeOAuthError as exc:
            return error(str(exc), 401 if "連携されていません" in str(exc) else 502)

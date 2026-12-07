"""OAuth and YouTube playlist operations for the personal MediaPlayer integration."""

import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import requests
from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer


GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_API_URL = "https://www.googleapis.com/youtube/v3"
YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube"


class YouTubeOAuthError(RuntimeError):
    """Raised when OAuth credentials or YouTube API operations are unavailable."""


def _request(method, url, **kwargs):
    kwargs.setdefault("timeout", 20)
    try:
        return requests.request(method, url, **kwargs)
    except requests.RequestException as exc:
        raise YouTubeOAuthError("Google APIに接続できませんでした。") from exc


def _client_config():
    client_id = os.getenv("YOUTUBE_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_OAUTH_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv(
        "YOUTUBE_OAUTH_REDIRECT_URI",
        "http://localhost:5000/api/youtube/oauth/callback",
    ).strip()
    if not client_id or not client_secret:
        raise YouTubeOAuthError("YouTube OAuthのClient ID / Client Secretが設定されていません。")
    if not redirect_uri:
        raise YouTubeOAuthError("YOUTUBE_OAUTH_REDIRECT_URIが設定されていません。")
    return client_id, client_secret, redirect_uri


def _state_serializer():
    _, client_secret, _ = _client_config()
    return URLSafeTimedSerializer(client_secret, salt="personalhub-youtube-oauth-state")


def _token_path():
    configured = os.getenv("YOUTUBE_OAUTH_TOKEN_PATH", "").strip()
    path = (
        Path(configured).expanduser()
        if configured
        else Path(current_app.instance_path) / "youtube_oauth_token.json"
    )
    if not path.is_absolute():
        path = Path(current_app.root_path).parent / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _read_token():
    path = _token_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise YouTubeOAuthError("保存済みYouTube認証情報を読み込めません。") from exc


def _write_token(token):
    path = _token_path()
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(token, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def build_authorization_url(next_url=None):
    client_id, _, redirect_uri = _client_config()
    safe_next = (
        next_url
        if isinstance(next_url, str)
        and next_url.startswith("/react/MediaPlayer/")
        and not next_url.startswith("//")
        else "/react/MediaPlayer/"
    )
    state = _state_serializer().dumps({
        "created_at": int(time.time()),
        "nonce": secrets.token_urlsafe(32),
        "next": safe_next,
    })
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": YOUTUBE_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def complete_authorization(code, state):
    client_id, client_secret, redirect_uri = _client_config()
    try:
        state_data = _state_serializer().loads(state, max_age=600)
    except (BadSignature, SignatureExpired) as exc:
        raise YouTubeOAuthError("OAuth stateが無効または期限切れです。最初から認証してください。") from exc

    response = _request(
        "POST", GOOGLE_TOKEN_URL,
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
    )
    if not response.ok:
        raise YouTubeOAuthError("Googleからアクセストークンを取得できませんでした。")
    token = response.json()
    if not token.get("access_token"):
        raise YouTubeOAuthError("Googleの認証応答にアクセストークンがありません。")

    token["expires_at"] = int(time.time()) + int(token.get("expires_in", 3600))
    previous = _read_token() or {}
    if not token.get("refresh_token"):
        token["refresh_token"] = previous.get("refresh_token")
    _write_token(token)
    next_url = state_data.get("next", "/react/MediaPlayer/")
    if (
        isinstance(next_url, str)
        and next_url.startswith("/react/MediaPlayer/")
        and not next_url.startswith("//")
    ):
        return next_url
    return "/react/MediaPlayer/"


def get_access_token():
    token = _read_token()
    if not token:
        raise YouTubeOAuthError("YouTubeアカウントが連携されていません。")

    if token.get("access_token") and int(token.get("expires_at", 0)) > int(time.time()) + 60:
        return token["access_token"]

    refresh_token = token.get("refresh_token")
    if not refresh_token:
        raise YouTubeOAuthError("認証情報の更新ができません。YouTubeアカウントを再連携してください。")

    client_id, client_secret, _ = _client_config()
    response = _request(
        "POST", GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
    )
    if not response.ok:
        raise YouTubeOAuthError("Google認証の更新に失敗しました。アカウントを再連携してください。")

    refreshed = response.json()
    token.update(refreshed)
    token["refresh_token"] = refreshed.get("refresh_token", refresh_token)
    token["expires_at"] = int(time.time()) + int(refreshed.get("expires_in", 3600))
    _write_token(token)
    return token["access_token"]


def is_connected():
    token = _read_token()
    return bool(token and token.get("refresh_token"))


def list_playlists():
    access_token = get_access_token()
    playlists = []
    page_token = None
    while True:
        params = {"part": "snippet,contentDetails", "mine": "true", "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        response = _request(
            "GET", f"{YOUTUBE_API_URL}/playlists",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if not response.ok:
            raise YouTubeOAuthError("YouTubeのプレイリスト一覧を取得できませんでした。")
        payload = response.json()
        for item in payload.get("items", []):
            snippet = item.get("snippet", {})
            playlists.append({
                "id": item.get("id"),
                "title": snippet.get("title", ""),
                "description": snippet.get("description", ""),
                "item_count": item.get("contentDetails", {}).get("itemCount", 0),
                "thumbnail": (snippet.get("thumbnails", {}).get("default") or {}).get("url"),
            })
        page_token = payload.get("nextPageToken")
        if not page_token:
            break
    return playlists


def add_video_to_playlist(playlist_id, video_id):
    if not playlist_id or not isinstance(playlist_id, str):
        raise ValueError("プレイリストを指定してください。")
    if not video_id or not isinstance(video_id, str) or len(video_id) > 64:
        raise ValueError("有効なYouTube動画IDを指定してください。")

    access_token = get_access_token()
    response = _request(
        "POST", f"{YOUTUBE_API_URL}/playlistItems",
        params={"part": "snippet"},
        headers={"Authorization": f"Bearer {access_token}"},
        json={
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        },
        timeout=20,
    )
    if not response.ok:
        raise YouTubeOAuthError("プレイリストへの動画追加に失敗しました。")
    item = response.json()
    return {
        "id": item.get("id"),
        "playlist_id": playlist_id,
        "video_id": video_id,
    }


def disconnect():
    path = _token_path()
    if path.exists():
        path.unlink()

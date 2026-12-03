"""Minimal Twitch Helix API client using app access tokens."""

import os
import time

import requests


TOKEN_URL = "https://id.twitch.tv/oauth2/token"
API_BASE_URL = "https://api.twitch.tv/helix"


class TwitchAPIError(RuntimeError):
    """Raised when Twitch authentication or API requests fail."""


class TwitchAPIClient:
    def __init__(self, client_id=None, client_secret=None, session=None):
        self.client_id = client_id or os.getenv("TWITCH_CLIENT_ID")
        self.client_secret = client_secret or os.getenv("TWITCH_CLIENT_SECRET")
        self.session = session or requests.Session()
        self._access_token = None
        self._token_expires_at = 0

    def _get_access_token(self):
        if not self.client_id or not self.client_secret:
            raise TwitchAPIError("TWITCH_CLIENT_IDとTWITCH_CLIENT_SECRETを設定してください。")

        if self._access_token and time.time() < self._token_expires_at - 60:
            return self._access_token

        try:
            response = self.session.post(
                TOKEN_URL,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "client_credentials",
                },
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise TwitchAPIError(f"Twitchアクセストークンの取得に失敗しました: {exc}") from exc
        except ValueError as exc:
            raise TwitchAPIError("Twitchアクセストークンのレスポンスを解析できません。") from exc

        token = payload.get("access_token")
        expires_in = payload.get("expires_in")
        if not token or not isinstance(expires_in, (int, float)):
            raise TwitchAPIError("Twitchアクセストークンのレスポンスが不正です。")

        self._access_token = token
        self._token_expires_at = time.time() + expires_in
        return token

    def _request(self, endpoint, params=None):
        headers = {
            "Client-Id": self.client_id,
            "Authorization": f"Bearer {self._get_access_token()}",
        }
        try:
            response = self.session.get(
                f"{API_BASE_URL}/{endpoint}",
                headers=headers,
                params=params,
                timeout=15,
            )
            if response.status_code == 401:
                self._access_token = None
                headers["Authorization"] = f"Bearer {self._get_access_token()}"
                response = self.session.get(
                    f"{API_BASE_URL}/{endpoint}",
                    headers=headers,
                    params=params,
                    timeout=15,
                )
            response.raise_for_status()
            return response.json().get("data", [])
        except requests.RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            raise TwitchAPIError(f"Twitch APIリクエストに失敗しました (HTTP {status}): {exc}") from exc
        except ValueError as exc:
            raise TwitchAPIError("Twitch APIのレスポンスを解析できません。") from exc

    def get_user_by_login(self, login):
        users = self._request("users", {"login": login})
        return users[0] if users else None

    def get_streams(self, user_ids):
        """Fetch live streams for up to 100 Twitch user IDs in one request."""
        unique_ids = list(dict.fromkeys(str(value) for value in user_ids if value))
        if len(unique_ids) > 100:
            raise ValueError("Get Streams APIは1リクエストにつき最大100ユーザーです。")
        if not unique_ids:
            return []
        params = [("user_id", user_id) for user_id in unique_ids]
        return self._request("streams", params)


_default_client = None


def get_twitch_client():
    """Return a process-wide client so the app access token is reused."""
    global _default_client
    if _default_client is None:
        _default_client = TwitchAPIClient()
    return _default_client

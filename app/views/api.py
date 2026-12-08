from flask import Blueprint

from app.views.media_api import register_media_routes
from app.views.media_playlist_api import register_media_playlist_routes
from app.views.comment_api import register_comment_routes
from app.views.youtube_api_view import register_youtube_routes
from app.views.youtube_playlist_api import register_youtube_playlist_routes
from app.views.markdown_api import register_markdown_routes
from app.views.calendar_api import register_calendar_routes
from app.views.clipboard_api import register_clipboard_routes
from app.views.database_api import register_database_routes
from app.views.vtuber_api import register_vtuber_routes
from app.views.twitch_api import register_twitch_routes
from app.views.youtube_monitor_api import register_youtube_monitor_routes
from app.views.youtube_comment_api import register_youtube_comment_routes
from app.views.my_progress_api import register_my_progress_routes
from app.views.habit_api import register_habit_routes


api_bp = Blueprint("api", __name__)

register_media_routes(api_bp)
register_media_playlist_routes(api_bp)
register_comment_routes(api_bp)
register_youtube_routes(api_bp)
register_youtube_playlist_routes(api_bp)
register_markdown_routes(api_bp)
register_calendar_routes(api_bp)
register_clipboard_routes(api_bp)
register_database_routes(api_bp)
register_vtuber_routes(api_bp)
register_twitch_routes(api_bp)
register_youtube_monitor_routes(api_bp)
register_youtube_comment_routes(api_bp)
register_my_progress_routes(api_bp)
register_habit_routes(api_bp)

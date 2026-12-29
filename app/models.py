from datetime import datetime
from zoneinfo import ZoneInfo
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
JST = ZoneInfo("Asia/Tokyo")

class VideoDataModel(db.Model):
    __tablename__ = 'videos'
    id = db.Column(db.String, primary_key=True)
    new_name = db.Column(db.String, nullable=False)
    path = db.Column(db.String(collation="NOCASE"), nullable=False)
    original_name = db.Column(db.String(collation="NOCASE"), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "new_name": self.new_name,
            "path": self.path,
            "original_name": self.original_name
        }

    def __repr__(self):
        return f"<VideoData(id={self.id}, original_name={self.original_name}, new_name={self.new_name}, path={self.path})>"

class MusicDataModel(db.Model):
    __tablename__ = 'musics'
    id = db.Column(db.String, primary_key=True)
    new_name = db.Column(db.String, nullable=False)
    path = db.Column(db.String(collation="NOCASE"), nullable=False)
    original_name = db.Column(db.String(collation="NOCASE"), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "new_name": self.new_name,
            "path": self.path,
            "original_name": self.original_name
        }

    def __repr__(self):
        return f"<MusicData(id={self.id}, original_name={self.original_name}, new_name={self.new_name}, path={self.path})>"

class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    video_id = db.Column(db.String(100), nullable=False) # 拡張子なしのID
    author = db.Column(db.String(50), default="ゲスト")  # 必要に応じて追加
    media_type = db.Column(db.String(20), default="video")
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(JST))

class Vocabulary(db.Model):
    __tablename__ = 'vocabularies'

    id = db.Column(db.Integer, primary_key=True)
    word = db.Column(db.String(255), nullable=False, unique=True)  # 単語
    meaning = db.Column(db.Text, nullable=False)                    # 意味
    source = db.Column(db.String(255), nullable=True)               # 出典
    tag = db.Column(db.String(255), nullable=True)                  # タグ
    created_at = db.Column(db.DateTime, default=datetime.utcnow)    # 初回登録日
    last_reviewed_at = db.Column(db.DateTime, nullable=True)        # 最終復習日

    def __repr__(self):
        return f"<Vocabulary {self.word}>"

class TwitchChannel(db.Model):
    """A Twitch channel registered independently from V-Portal VTuber data."""

    __tablename__ = "twitch_channels"

    twitch_user_id = db.Column(db.String(32), primary_key=True)
    user_login = db.Column(db.String(25), nullable=False, index=True)
    channel_url = db.Column(db.String(255), nullable=False)
    is_monitoring = db.Column(db.Boolean, nullable=False, default=True)
    baseline_pending = db.Column(db.Boolean, nullable=False, default=True)
    auto_open = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    def to_dict(self):
        return {
            "twitch_user_id": self.twitch_user_id,
            "user_login": self.user_login,
            "channel_url": self.channel_url,
            "is_monitoring": self.is_monitoring,
            "baseline_pending": self.baseline_pending,
            "auto_open": self.auto_open,
        }


class TwitchStreamState(db.Model):
    """Latest known live state for each registered Twitch channel."""

    __tablename__ = "twitch_stream_states"

    twitch_user_id = db.Column(
        db.String(32),
        db.ForeignKey("twitch_channels.twitch_user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    is_live = db.Column(db.Boolean, nullable=False, default=False)
    stream_id = db.Column(db.String(64), nullable=True)
    title = db.Column(db.Text, nullable=True)
    game_name = db.Column(db.String(255), nullable=True)
    started_at = db.Column(db.String(40), nullable=True)
    thumbnail_url = db.Column(db.Text, nullable=True)
    stream_url = db.Column(db.String(255), nullable=True)
    detected_at = db.Column(db.String(40), nullable=True)
    last_opened_stream_id = db.Column(db.String(64), nullable=True)
    last_processed_stream_id = db.Column(db.String(64), nullable=True)

    def to_dict(self):
        return {
            "twitch_user_id": self.twitch_user_id,
            "is_live": self.is_live,
            "stream_id": self.stream_id,
            "title": self.title,
            "game_name": self.game_name,
            "started_at": self.started_at,
            "thumbnail_url": self.thumbnail_url,
            "stream_url": self.stream_url,
            "detected_at": self.detected_at,
            "last_opened_stream_id": self.last_opened_stream_id,
            "last_processed_stream_id": self.last_processed_stream_id,
        }


class TwitchMonitorConfig(db.Model):
    """Singleton configuration controlling the Twitch monitoring loop."""

    __tablename__ = "twitch_monitor_config"

    id = db.Column(db.Integer, primary_key=True, default=1)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    baseline_pending = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

class YoutubeChannel(db.Model):
    """A YouTube channel registered independently from V-Portal VTuber data."""

    __tablename__ = "youtube_channels"

    channel_id = db.Column(db.String(24), primary_key=True)
    channel_name = db.Column(db.String(255), nullable=False)
    channel_url = db.Column(db.String(500), nullable=False)
    is_monitoring = db.Column(db.Boolean, nullable=False, default=True)
    auto_open = db.Column(db.Boolean, nullable=False, default=True)
    baseline_pending = db.Column(db.Boolean, nullable=False, default=True)
    last_checked_at = db.Column(db.String(40), nullable=True)
    last_error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )


class YoutubeStreamState(db.Model):
    """Latest known live state for each registered YouTube channel."""

    __tablename__ = "youtube_stream_states"

    channel_id = db.Column(
        db.String(24),
        db.ForeignKey("youtube_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    is_live = db.Column(db.Boolean, nullable=False, default=False)
    stream_id = db.Column(db.String(32), nullable=True)
    title = db.Column(db.Text, nullable=True)
    thumbnail_url = db.Column(db.Text, nullable=True)
    stream_url = db.Column(db.String(500), nullable=True)
    started_at = db.Column(db.String(40), nullable=True)
    detected_at = db.Column(db.String(40), nullable=True)
    last_opened_stream_id = db.Column(db.String(32), nullable=True)
    last_processed_stream_id = db.Column(db.String(32), nullable=True)

    def to_dict(self):
        return {
            "channel_id": self.channel_id,
            "is_live": self.is_live,
            "stream_id": self.stream_id,
            "title": self.title,
            "thumbnail_url": self.thumbnail_url,
            "stream_url": self.stream_url,
            "started_at": self.started_at,
            "detected_at": self.detected_at,
            "last_opened_stream_id": self.last_opened_stream_id,
            "last_processed_stream_id": self.last_processed_stream_id,
        }


class YoutubeMonitorConfig(db.Model):
    """Singleton configuration controlling the YouTube monitoring loop."""

    __tablename__ = "youtube_monitor_config"

    id = db.Column(db.Integer, primary_key=True, default=1)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    baseline_pending = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

class Habit(db.Model):
    """習慣マスタ。削除時は論理削除して過去記録を保持する。"""

    __tablename__ = "habits"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(JST),
        onupdate=lambda: datetime.now(JST),
    )
    deleted_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "deleted_at": self.deleted_at.isoformat() if self.deleted_at else None,
        }


class HabitRecord(db.Model):
    """日々の習慣実施記録。"""

    __tablename__ = "habit_records"

    id = db.Column(db.Integer, primary_key=True)
    habit_id = db.Column(
        db.Integer,
        db.ForeignKey("habits.id"),
        nullable=False,
        index=True,
    )
    record_date = db.Column(db.Date, nullable=False, index=True)
    # 既存の時間記録との互換性を保つため duration_minutes は残す。
    duration_minutes = db.Column(db.Integer, nullable=False, default=0)
    record_type = db.Column(db.String(20), nullable=False, default="duration")
    count_value = db.Column(db.Integer, nullable=True)
    memo = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(JST),
        onupdate=lambda: datetime.now(JST),
    )

    habit = db.relationship("Habit", backref=db.backref("records", lazy="dynamic"))

    def to_dict(self):
        return {
            "id": self.id,
            "habit_id": self.habit_id,
            "habit_name": self.habit.name if self.habit else None,
            "date": self.record_date.isoformat(),
            "duration_minutes": self.duration_minutes,
            "record_type": self.record_type or "duration",
            "count_value": self.count_value,
            "value": self.count_value if self.record_type == "count" else self.duration_minutes,
            "memo": self.memo or "",
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class MediaPlaylist(db.Model):
    """永続化されたローカルメディアプレイリスト。"""
    __tablename__ = "media_playlists"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST), onupdate=lambda: datetime.now(JST))
    items = db.relationship("MediaPlaylistItem", backref="playlist", cascade="all, delete-orphan", order_by="MediaPlaylistItem.position", lazy="select")


class MediaPlaylistItem(db.Model):
    """プレイリスト内の動画・音声と表示順。"""
    __tablename__ = "media_playlist_items"
    __table_args__ = (
        db.UniqueConstraint("playlist_id", "media_type", "media_id", name="uq_media_playlist_item"),
        db.UniqueConstraint("playlist_id", "position", name="uq_media_playlist_position"),
        db.CheckConstraint("media_type IN ('video', 'audio')", name="ck_media_playlist_type"),
    )

    id = db.Column(db.Integer, primary_key=True)
    playlist_id = db.Column(db.Integer, db.ForeignKey("media_playlists.id", ondelete="CASCADE"), nullable=False, index=True)
    media_id = db.Column(db.String, nullable=False)
    media_type = db.Column(db.String(20), nullable=False)
    position = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(JST))


class WatchLaterVideo(db.Model):
    """V-Portal / DataManager shared YouTube watch-later entry."""

    __tablename__ = "watch_later_videos"

    video_id = db.Column(db.String(32), primary_key=True)
    title = db.Column(db.Text, nullable=False, default="タイトル不明")
    channel_name = db.Column(db.String(255), nullable=False, default="")
    thumbnail_url = db.Column(db.Text, nullable=False, default="")
    video_url = db.Column(db.Text, nullable=False, default="")
    added_at = db.Column(db.String(40), nullable=False)

    def to_dict(self):
        return {
            "videoId": self.video_id,
            "title": self.title,
            "channelName": self.channel_name,
            "thumbnailUrl": self.thumbnail_url,
            "videoUrl": self.video_url,
            "addedAt": self.added_at,
        }

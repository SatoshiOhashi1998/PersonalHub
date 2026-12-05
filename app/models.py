from datetime import date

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
    duration_minutes = db.Column(db.Integer, nullable=False)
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
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

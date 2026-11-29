"""CSV-backed VTuber master data service."""

import csv
from pathlib import Path

from flask import current_app


REQUIRED_COLUMNS = {
    "id",
    "name",
    "twitter_id",
    "youtube_id",
    "group",
    "enabled",
    "favorite",
}


def _parse_bool(value, *, field_name, row_number):
    normalized = (value or "").strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ValueError(
        f"vtubers.csv {row_number}行目: {field_name}は "
        "true または false を指定してください。"
    )


def load_vtubers():
    """Load and validate VTuber records from app/static/csv/vtubers.csv."""
    csv_path = Path(current_app.root_path) / "static" / "csv" / "vtubers.csv"
    if not csv_path.is_file():
        raise FileNotFoundError(f"VTuber CSVが見つかりません: {csv_path}")

    records = []
    seen_ids = set()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        columns = set(reader.fieldnames or [])
        missing_columns = REQUIRED_COLUMNS - columns
        if missing_columns:
            missing = ", ".join(sorted(missing_columns))
            raise ValueError(f"vtubers.csvに必要な列がありません: {missing}")

        for row_number, row in enumerate(reader, start=2):
            if not any((value or "").strip() for value in row.values()):
                continue

            raw_id = (row.get("id") or "").strip()
            name = (row.get("name") or "").strip()
            if not raw_id or not name:
                raise ValueError(
                    f"vtubers.csv {row_number}行目: idとnameは必須です。"
                )

            try:
                vtuber_id = int(raw_id)
            except ValueError as exc:
                raise ValueError(
                    f"vtubers.csv {row_number}行目: idは整数で指定してください。"
                ) from exc

            if vtuber_id in seen_ids:
                raise ValueError(
                    f"vtubers.csv {row_number}行目: id={vtuber_id}が重複しています。"
                )
            seen_ids.add(vtuber_id)

            records.append({
                "id": vtuber_id,
                "name": name,
                "twitter_id": (row.get("twitter_id") or "").strip().lstrip("@"),
                "youtube_id": (row.get("youtube_id") or "").strip(),
                "group": (row.get("group") or "").strip(),
                "enabled": _parse_bool(
                    row.get("enabled"), field_name="enabled", row_number=row_number
                ),
                "favorite": _parse_bool(
                    row.get("favorite"), field_name="favorite", row_number=row_number
                ),
            })

    return records

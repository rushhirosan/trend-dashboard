"""日次サムネは一覧と詳細で同じ URL を指す（ファイルまたは DB）。"""

from pathlib import Path

from services.summary.summary_pages import daily_thumb_filename, daily_thumb_url

_KNOWN_DAY = "2026-11-24"


def _touch_thumb(tmp_path: Path, region: str, day: str) -> Path:
    thumb_dir = tmp_path / region
    thumb_dir.mkdir(parents=True, exist_ok=True)
    path = thumb_dir / f"{day}.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


def test_daily_thumb_filename_jp_known_day(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "services.summary.summary_pages._DAILY_THUMB_DIR",
        tmp_path,
    )
    _touch_thumb(tmp_path, "jp", _KNOWN_DAY)
    path = daily_thumb_filename(_KNOWN_DAY, "jp")
    assert path == f"images/summaries/daily/jp/{_KNOWN_DAY}.png"


def test_daily_thumb_filename_missing_day(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "services.summary.summary_pages._DAILY_THUMB_DIR",
        tmp_path,
    )
    assert daily_thumb_filename("2026-01-01", "jp") is None


def test_daily_thumb_filename_us_known_day(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "services.summary.summary_pages._DAILY_THUMB_DIR",
        tmp_path,
    )
    _touch_thumb(tmp_path, "us", _KNOWN_DAY)
    path = daily_thumb_filename(_KNOWN_DAY, "us")
    assert path == f"images/summaries/daily/us/{_KNOWN_DAY}.png"


def test_daily_thumb_filename_rejects_bad_id():
    assert daily_thumb_filename("2026-W43", "jp") is None


def test_daily_thumb_url_points_at_shared_route(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "services.summary.summary_pages._DAILY_THUMB_DIR",
        tmp_path,
    )
    _touch_thumb(tmp_path, "jp", _KNOWN_DAY)
    _touch_thumb(tmp_path, "us", _KNOWN_DAY)
    assert daily_thumb_url(_KNOWN_DAY, "jp") == f"/summaries/daily/{_KNOWN_DAY}/thumb"
    assert daily_thumb_url(_KNOWN_DAY, "us") == f"/us/summaries/daily/{_KNOWN_DAY}/thumb"


def test_daily_thumb_url_missing_day(monkeypatch):
    monkeypatch.setattr(
        "services.summary.summary_store.has_thumb",
        lambda *args, **kwargs: False,
    )
    assert daily_thumb_url("2026-01-01", "jp") is None


def test_daily_thumb_url_uses_db_when_file_is_absent(monkeypatch):
    monkeypatch.setattr(
        "services.summary.summary_store.has_thumb",
        lambda *args, **kwargs: True,
    )
    assert daily_thumb_url("2026-01-01", "jp") == "/summaries/daily/2026-01-01/thumb"

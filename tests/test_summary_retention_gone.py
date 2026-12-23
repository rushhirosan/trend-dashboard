"""保持期間超過のサマリー URL は 410 Gone + noindex。"""

from datetime import date, timedelta

import pytest

from services.summary.summary_pages import is_summary_retention_expired


@pytest.fixture(scope="module")
def app_client():
    from app import create_app

    app, _scheduler = create_app()
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client


def test_is_summary_retention_expired_daily():
    today = date(2026, 12, 7)
    assert is_summary_retention_expired("daily", "2026-08-03", today=today) is True
    assert is_summary_retention_expired("daily", "2026-12-05", today=today) is False
    assert is_summary_retention_expired("daily", "not-a-date", today=today) is False


def test_is_summary_retention_expired_weekly():
    today = date(2026, 12, 7)
    # 週次は約90日。W30 の月曜は 2026-07-20 → 期限切れ
    assert is_summary_retention_expired("weekly", "2026-W30", today=today) is True
    # W40 の月曜は 2026-09-28。90日窓ならまだ公開中
    assert is_summary_retention_expired("weekly", "2026-W40", today=today) is False
    # 直近週は期限内（カレンダー依存を避けるため「今日から数日」の週は見ない）
    recent_monday = today - timedelta(days=today.weekday())
    iso = recent_monday.isocalendar()
    recent_week = f"{iso.year}-W{iso.week:02d}"
    assert is_summary_retention_expired("weekly", recent_week, today=today) is False
    assert is_summary_retention_expired("weekly", "bad-id", today=today) is False


def test_expired_daily_returns_410_with_noindex(app_client):
    res = app_client.get("/summaries/daily/2026-08-03")
    assert res.status_code == 410
    html = res.get_data(as_text=True)
    assert 'name="robots" content="noindex, follow"' in html
    assert "/summaries" in html
    assert "公開終了" in html


def test_expired_us_daily_returns_410_english(app_client):
    res = app_client.get("/us/summaries/daily/2026-08-03")
    assert res.status_code == 410
    html = res.get_data(as_text=True)
    assert 'name="robots" content="noindex, follow"' in html
    assert "no longer" in html.lower() or "preview window" in html.lower()


def test_expired_weekly_returns_410(app_client):
    res = app_client.get("/us/summaries/weekly/2026-W30")
    assert res.status_code == 410
    assert b"noindex" in res.data


def test_invalid_daily_id_still_404(app_client):
    res = app_client.get("/summaries/daily/not-a-date")
    assert res.status_code == 404


def test_expired_daily_thumb_returns_410(app_client):
    res = app_client.get("/summaries/daily/2026-08-03/thumb")
    assert res.status_code == 410

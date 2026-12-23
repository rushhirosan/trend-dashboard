"""サマリー原稿の DB 公開経路（summary_store 優先・ファイル fallback・upsert API）のテスト"""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from flask import Flask

from services.summary import summary_pages, summary_store

JST = timezone(timedelta(hours=9))


def _daily_md(business_day: str, one_liner: str, status: str = "draft") -> str:
    return f"""---
status: {status}
generator: openai
business_day: "{business_day}"
snapshot_slots_included: ["07", "13", "19", "01"]
---

# 日次サマリー — {business_day}

## 昨日の注目

{one_liner}

## 📈 昨日いちばん動いた3つ

1. [Topic A](https://example.com/a)（Source）
"""


@pytest.fixture
def daily_dir(tmp_path, monkeypatch):
    d = tmp_path / "daily"
    d.mkdir()
    monkeypatch.setattr(summary_pages, "_DAILY_DIR", d)
    # 既定では DB は空（= ファイル fallback）
    monkeypatch.setattr(summary_store, "get_document", lambda *a, **k: None)
    monkeypatch.setattr(summary_store, "list_documents", lambda *a, **k: [])
    return d


def _recent_day(days_ago: int = 1) -> str:
    return (datetime.now(JST).date() - timedelta(days=days_ago)).isoformat()


def test_load_daily_page_falls_back_to_file(daily_dir):
    day = _recent_day()
    (daily_dir / f"{day}.md").write_text(_daily_md(day, "ファイル版の一行結論です。"), encoding="utf-8")

    page = summary_pages.load_daily_page(day, region="jp", allow_draft=True)
    assert page is not None
    assert "ファイル版の一行結論です。" in page["one_liner"]


def test_load_daily_page_prefers_db(daily_dir, monkeypatch):
    day = _recent_day()
    (daily_dir / f"{day}.md").write_text(_daily_md(day, "ファイル版の一行結論です。"), encoding="utf-8")
    monkeypatch.setattr(
        summary_store,
        "get_document",
        lambda kind, region, doc_id: _daily_md(day, "DB版の一行結論です。"),
    )

    page = summary_pages.load_daily_page(day, region="jp", allow_draft=True)
    assert page is not None
    assert "DB版の一行結論です。" in page["one_liner"]


def test_load_daily_page_mechanical_preview_lead(daily_dir):
    day = _recent_day()
    md = f"""---
status: draft
generator: mechanical
business_day: "{day}"
preview_lead: "機械生成の Web リードです。"
snapshot_slots_included: ["07", "13", "19", "01"]
---

# 日次サマリー — {day}

## 📈 昨日いちばん動いた3つ

1. [Topic A](https://example.com/a)（Source）
"""
    (daily_dir / f"{day}.md").write_text(md, encoding="utf-8")

    page = summary_pages.load_daily_page(day, region="jp", allow_draft=True)
    assert page is not None
    assert "機械生成の Web リードです。" in page["one_liner"]


def test_load_daily_page_replaces_flat_sticky_news_lead(daily_dir):
    """フラットなニュース首位 teaser は急上昇先頭の文に差し替える。"""
    day = _recent_day()
    md = f"""---
status: draft
generator: mechanical
business_day: "{day}"
teaser: "ニュースでは「北日本と東日本中心 9日も大気の状態が非常に不安定の見込み」が一日を通して上位（7時1位 → 13時1位 → 19時1位）。"
preview_lead: "ニュースでは「北日本と東日本中心 9日も大気の状態が非常に不安定の見込み」が一日を通して上位（7時1位 → 13時1位 → 19時1位）。"
snapshot_slots_included: ["07", "13", "19", "01"]
---

# 日次サマリー — {day}

## 📈 昨日いちばん動いた3つ

1. [お散歩カーに電動アシスト搭載](https://example.com/a)（World News · 7時圏外 → 13時1位 → 19時1位）
"""
    (daily_dir / f"{day}.md").write_text(md, encoding="utf-8")

    page = summary_pages.load_daily_page(day, region="jp", allow_draft=True)
    assert page is not None
    assert "お散歩カー" in page["one_liner"]
    assert "北日本" not in page["one_liner"]
    assert "大きく動いた" in page["one_liner"]


def test_load_daily_page_keeps_moved_news_lead(daily_dir):
    """日内に動いたニュース首位リードは急上昇へ差し替えない。"""
    day = _recent_day()
    md = f"""---
status: draft
generator: mechanical
business_day: "{day}"
preview_lead: "ニュースでは「Emooove」が一日を通して上位（7時3位 → 13時2位 → 19時1位）。"
snapshot_slots_included: ["07", "13", "19", "01"]
---

# 日次サマリー — {day}

## 📈 昨日いちばん動いた3つ

1. [別トピック](https://example.com/a)（World News · 7時圏外 → 13時1位 → 19時1位）
"""
    (daily_dir / f"{day}.md").write_text(md, encoding="utf-8")

    page = summary_pages.load_daily_page(day, region="jp", allow_draft=True)
    assert page is not None
    assert "Emooove" in page["one_liner"]
    assert "別トピック" not in page["one_liner"]


def test_load_weekly_page_mechanical_preview_lead(tmp_path, monkeypatch):
    weekly_dir = tmp_path / "weekly"
    weekly_dir.mkdir()
    monkeypatch.setattr(summary_pages, "_WEEKLY_DIR", weekly_dir)
    monkeypatch.setattr(summary_store, "get_document", lambda *a, **k: None)
    monkeypatch.setattr(summary_store, "list_documents", lambda *a, **k: [])

    d = datetime.now(JST).date() - timedelta(days=3)
    y, w, _ = d.isocalendar()
    week_id = f"{y}-W{w:02d}"
    md = f"""---
status: draft
generator: mechanical
iso_week: "{week_id}"
week_range_jst: "2026-01-01 〜 2026-01-07"
preview_lead: "機械生成の週次リードです。"
---

# 週次サマリー — {week_id}

## 📈 先週いちばん動いた話題

1. [Topic A](https://example.com/a)（Source）

## 🔥 週のホットトピック

### 1. [Hot A](https://example.com/hot)（News）

## 📊 カテゴリ別 — 先週の top3

#### ニュース

1. [Cat A](https://example.com/cat)（NHK）
> 12-15 1位
"""
    (weekly_dir / f"{week_id}.md").write_text(md, encoding="utf-8")

    page = summary_pages.load_weekly_page(week_id, region="jp", allow_draft=True)
    assert page is not None
    assert "機械生成の週次リード" in str(page["flow"]["jp"])
    assert page["categories"][0]["name"] == "ニュース"
    assert page["categories"][0]["items"][0]["title"] == "Cat A"
    assert all("カテゴリ別" not in label for label in page["locked_sections"])
    assert any("ホットトピック" in label for label in page["locked_sections"])


def test_load_daily_page_outside_retention_returns_none(daily_dir):
    old_day = _recent_day(days_ago=30)
    (daily_dir / f"{old_day}.md").write_text(_daily_md(old_day, "古い原稿です。"), encoding="utf-8")

    assert summary_pages.load_daily_page(old_day, region="jp", allow_draft=True) is None


def test_list_published_merges_db_and_filters_retention(daily_dir, monkeypatch):
    recent_file = _recent_day(days_ago=2)
    old_file = _recent_day(days_ago=30)
    db_only = _recent_day(days_ago=1)
    (daily_dir / f"{recent_file}.md").write_text(_daily_md(recent_file, "ファイル分。"), encoding="utf-8")
    (daily_dir / f"{old_file}.md").write_text(_daily_md(old_file, "期限切れ分。"), encoding="utf-8")
    monkeypatch.setattr(
        summary_store,
        "list_documents",
        lambda kind, region: [
            (db_only, _daily_md(db_only, "DBのみの分。"), datetime.now(JST))
        ],
    )

    ids = [d for d, _ in summary_pages.list_published_daily(region="jp", allow_draft=True)]
    assert ids == sorted([recent_file, db_only], reverse=True)
    assert old_file not in ids


# --- upsert API ---------------------------------------------------------

@pytest.fixture
def client():
    from routes.data_routes import data_bp

    app = Flask(__name__)
    app.register_blueprint(data_bp)
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


_PAYLOAD = {
    "kind": "daily",
    "region": "jp",
    "id": "2026-07-17",
    "body_md": "---\nstatus: draft\ngenerator: openai\n---\n\n本文",
}


def test_upsert_endpoint_disabled_without_token(client, monkeypatch):
    monkeypatch.delenv("SUMMARY_UPSERT_TOKEN", raising=False)
    res = client.post("/api/summaries/documents", json=_PAYLOAD)
    assert res.status_code == 503


def test_upsert_endpoint_rejects_bad_token(client, monkeypatch):
    monkeypatch.setenv("SUMMARY_UPSERT_TOKEN", "secret-token")
    res = client.post(
        "/api/summaries/documents",
        json=_PAYLOAD,
        headers={"Authorization": "Bearer wrong"},
    )
    assert res.status_code == 401


def test_upsert_endpoint_validates_payload(client, monkeypatch):
    monkeypatch.setenv("SUMMARY_UPSERT_TOKEN", "secret-token")
    res = client.post(
        "/api/summaries/documents",
        json={**_PAYLOAD, "id": "not-a-date"},
        headers={"Authorization": "Bearer secret-token"},
    )
    assert res.status_code == 400


@patch("services.summary.summary_store.upsert_document", return_value=True)
def test_upsert_endpoint_success(mock_upsert, client, monkeypatch):
    monkeypatch.setenv("SUMMARY_UPSERT_TOKEN", "secret-token")
    res = client.post(
        "/api/summaries/documents",
        json=_PAYLOAD,
        headers={"Authorization": "Bearer secret-token"},
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["success"] is True
    mock_upsert.assert_called_once_with("daily", "jp", "2026-07-17", _PAYLOAD["body_md"])


@patch("services.summary.summary_store.upsert_thumb", return_value=True)
def test_upsert_thumb_endpoint_success(mock_upsert, client, monkeypatch):
    monkeypatch.setenv("SUMMARY_UPSERT_TOKEN", "secret-token")
    res = client.post(
        "/api/summaries/thumbs",
        json={
            "kind": "daily",
            "region": "jp",
            "id": "2026-10-26",
            "content_type": "image/png",
            "image_b64": "aGVsbG8=",
        },
        headers={"Authorization": "Bearer secret-token"},
    )
    assert res.status_code == 200
    mock_upsert.assert_called_once_with("daily", "jp", "2026-10-26", b"hello", "image/png")


def test_get_document_exists_requires_token(client, monkeypatch):
    monkeypatch.delenv("SUMMARY_UPSERT_TOKEN", raising=False)
    res = client.get(
        "/api/summaries/documents",
        query_string={"kind": "daily", "region": "jp", "id": "2026-08-26"},
    )
    assert res.status_code == 503


@patch("services.summary.summary_store.has_document", return_value=True)
def test_get_document_exists_true(mock_has, client, monkeypatch):
    monkeypatch.setenv("SUMMARY_UPSERT_TOKEN", "secret-token")
    res = client.get(
        "/api/summaries/documents",
        query_string={"kind": "daily", "region": "jp", "id": "2026-08-26"},
        headers={"Authorization": "Bearer secret-token"},
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["success"] is True
    assert data["exists"] is True
    mock_has.assert_called_once_with("daily", "jp", "2026-08-26")


@patch("services.summary.summary_store.has_document", return_value=False)
def test_get_document_exists_false(mock_has, client, monkeypatch):
    monkeypatch.setenv("SUMMARY_UPSERT_TOKEN", "secret-token")
    res = client.get(
        "/api/summaries/documents",
        query_string={"kind": "daily", "region": "us", "id": "2026-08-26"},
        headers={"Authorization": "Bearer secret-token"},
    )
    assert res.status_code == 200
    assert res.get_json()["exists"] is False


@patch("services.summary.summary_store.has_document", return_value=None)
def test_get_document_exists_db_error(mock_has, client, monkeypatch):
    monkeypatch.setenv("SUMMARY_UPSERT_TOKEN", "secret-token")
    res = client.get(
        "/api/summaries/documents",
        query_string={"kind": "daily", "region": "jp", "id": "2026-08-26"},
        headers={"Authorization": "Bearer secret-token"},
    )
    assert res.status_code == 500


def test_weekly_monday_parsing():
    assert summary_store.weekly_monday("2026-W29") == date(2026, 7, 13)
    assert summary_store.weekly_monday("invalid") is None


def test_has_document_invalid_id_returns_none():
    assert summary_store.has_document("daily", "jp", "not-a-date") is None


def test_has_document_true_false_and_db_error(monkeypatch):
    class _Cursor:
        def __init__(self, row):
            self._row = row

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, *_args, **_kwargs):
            return None

        def fetchone(self):
            return self._row

    class _Conn:
        def __init__(self, row):
            self._row = row

        def cursor(self):
            return _Cursor(self._row)

    class _ConnCtx:
        def __init__(self, inner):
            self.inner = inner

        def __enter__(self):
            return self.inner

        def __exit__(self, *args):
            return False

    class _Cache:
        def __init__(self, row):
            self._row = row

        def get_connection(self):
            return _ConnCtx(_Conn(self._row))

    monkeypatch.setattr(summary_store, "TrendsCache", lambda: _Cache((1,)))
    assert summary_store.has_document("daily", "jp", "2026-08-26") is True

    monkeypatch.setattr(summary_store, "TrendsCache", lambda: _Cache(None))
    assert summary_store.has_document("daily", "us", "2026-08-26") is False

    class _Boom:
        def get_connection(self):
            raise RuntimeError("db down")

    monkeypatch.setattr(summary_store, "TrendsCache", lambda: _Boom())
    assert summary_store.has_document("daily", "jp", "2026-08-26") is None

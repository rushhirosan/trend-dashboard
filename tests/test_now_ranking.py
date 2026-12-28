"""いまの1位文（SEO / AI が引用する先頭文）"""

from datetime import datetime

import pytz

from services.ssr_data import build_now_ranking

JST = pytz.timezone("Asia/Tokyo")
# 20:30 JST は直近版が 19時
NOW = datetime(2026, 10, 17, 20, 30, tzinfo=JST)


def test_jp_sentence_lists_three_number_ones():
    got = build_now_ranking(
        {
            "news": [{"title": "台風のニュース"}],
            "youtube": [{"title": "紹介映像"}],
            "google": [{"keyword": "検索語"}],
        },
        variant="jp",
        now=NOW,
    )
    assert got["title"] == (
        "トレンドランキング リアルタイム｜検索・YouTube・ニュース"
    )
    assert got["sentence"] == (
        "10月17日 19時（JST）の日本。"
        "ニュース1位は「台風のニュース」、YouTube1位は「紹介映像」、Googleトレンド1位は「検索語」。"
    )
    assert got["description"].startswith(
        "トレンドランキング リアルタイム。"
        "複数サービスのトレンドを1か所で比較。1日4回更新。"
    )
    assert len(got["description"]) <= 155
    assert "…" not in got["description"]
    assert got["sentence"] in got["description"] or got["description"].endswith("1日4回更新。")


def test_jp_sentence_skips_missing_sources():
    got = build_now_ranking(
        {"youtube": [{"title": "動画だけ"}]},
        variant="jp",
        now=NOW,
    )
    assert "YouTube1位は「動画だけ」" in got["sentence"]
    assert "ニュース1位" not in got["sentence"]
    assert "Googleトレンド1位" not in got["sentence"]


def test_jp_sentence_without_data_still_states_ranks():
    got = build_now_ranking({}, variant="jp", now=NOW)
    assert "10月17日 19時（JST）の日本のトレンド順位" in got["sentence"]
    assert "1位" in got["sentence"]
    assert "「」" not in got["sentence"]


def test_us_sentence_prefers_cnn_and_quotes_ranks():
    got = build_now_ranking(
        {
            "cnn": [{"title": "CNN lead"}],
            "worldnews": [{"title": "Wire lead"}],
            "youtube": [{"title": "A video"}],
            "google": [{"keyword": "search term"}],
        },
        variant="us",
        now=NOW,
    )
    assert got["title"] == "US trends today — Google, YouTube and news in one screen"
    assert got["sentence"].startswith("Oct 17, 19:00 JST. Current U.S. trends: ")
    assert got["description"].startswith(
        "US trends today. Compare search, YouTube, news and more in one place. "
        "Updated 4 times daily."
    )
    assert len(got["description"]) <= 155
    assert "…" not in got["description"]
    assert 'news #1 is "CNN lead"' in got["sentence"]
    assert "Wire lead" not in got["sentence"]
    assert 'YouTube #1 is "A video"' in got["sentence"]
    assert 'Google Trends #1 is "search term"' in got["sentence"]


def test_rank_name_strips_quotes_and_truncates():
    long_title = "あ" * 50
    got = build_now_ranking(
        {"news": [{"title": f"「{long_title}」"}]},
        variant="jp",
        now=NOW,
    )
    assert "「「" not in got["sentence"]
    assert "…" in got["sentence"]
    assert "あ" * 50 not in got["sentence"]


def test_jp_description_keeps_value_prop_when_ranks_are_long():
    long_title = "あ" * 40
    got = build_now_ranking(
        {
            "news": [{"title": long_title}],
            "youtube": [{"title": long_title}],
            "google": [{"keyword": long_title}],
        },
        variant="jp",
        now=NOW,
    )
    assert got["description"] == (
        "トレンドランキング リアルタイム。"
        "複数サービスのトレンドを1か所で比較。1日4回更新。"
    )
    assert "…" not in got["description"]

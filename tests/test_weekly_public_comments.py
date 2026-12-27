"""services.summary.weekly_public_comments unit tests (no network)."""

from datetime import date

from services.summary.weekly_public_comments import (
    build_search_query,
    enrich_public_topics_with_article_comments,
    extract_page_evidence,
    fetch_page_evidence,
    is_strong_article_comment,
    observation_url_is_weak,
    parse_google_news_rss,
    unwrap_google_news_url,
)


def test_is_strong_article_comment_jp_and_us():
    jp = (
        "11月24日、オリコンは、Mrs. GREEN APPLEのMVが公開された、と書きました。"
        " https://www.oricon.co.jp/news/1/"
    )
    assert is_strong_article_comment(jp, region="jp")
    us = (
        "On November 23, Variety reported that Marvel released the trailer. "
        "https://variety.com/a"
    )
    assert is_strong_article_comment(us, region="us")
    assert not is_strong_article_comment("Thirty-four days before she https://tmdb.org/x", region="jp")
    assert not is_strong_article_comment("https://example.com/only", region="us")


def test_observation_url_is_weak():
    assert observation_url_is_weak("https://www.google.com/search?q=x")
    assert observation_url_is_weak("https://www.youtube.com/watch?v=1")
    assert observation_url_is_weak("https://books.rakuten.co.jp/rb/1/")
    assert not observation_url_is_weak("https://www.oricon.co.jp/news/1/")


def test_parse_google_news_rss_filters_by_week():
    xml = """<?xml version="1.0"?>
    <rss><channel>
      <item>
        <title>In week</title>
        <link>https://news.example/in</link>
        <pubDate>Wed, 25 Nov 2026 12:00:00 GMT</pubDate>
        <source>Example</source>
      </item>
      <item>
        <title>Out of week</title>
        <link>https://news.example/out</link>
        <pubDate>Mon, 01 Nov 2026 12:00:00 GMT</pubDate>
        <source>Example</source>
      </item>
    </channel></rss>
    """
    items = parse_google_news_rss(
        xml, week_mon=date(2026, 11, 23), week_sun=date(2026, 11, 29)
    )
    assert len(items) == 1
    assert items[0]["title"] == "In week"


def test_extract_page_evidence_reads_og_and_p():
    html = """
    <html><head>
    <meta property="og:description" content="Box office hit." />
    </head><body>
    <p>Short</p>
    <p>This is a longer paragraph with enough characters about the film release.</p>
    </body></html>
    """
    text = extract_page_evidence(html)
    assert "Box office hit." in text
    assert "longer paragraph" in text


def test_enrich_selects_topics_with_mocked_search_and_llm(monkeypatch):
    mon, sun = date(2026, 11, 23), date(2026, 11, 29)
    topics = [
        {"title": "Weak Only", "url": "https://www.google.com/search?q=w"},
        {"title": "Good Film", "url": "https://www.google.com/search?q=g"},
        {"title": "Also Good", "url": "https://www.youtube.com/watch?v=1"},
    ]

    def fake_search(query, **kwargs):
        if "Good Film" in query:
            return [{"title": "Film news", "url": "https://news.example/film", "source": "CBC"}]
        if "Also Good" in query:
            return [{"title": "Music news", "url": "https://news.example/music", "source": "Oricon"}]
        return []

    def fake_fetch(url):
        if "film" in url:
            return url, "The film passed one hundred million dollars at the worldwide box office this week."
        if "music" in url:
            return url, "The music video premiered on the official YouTube channel on November 23."
        return "", ""

    def fake_llm(**kwargs):
        title = kwargs["topic_title"]
        url = kwargs["article_url"]
        if title == "Good Film":
            return (
                "11月25日、CBCは、映画の世界興行収入が1億ドルを超えた、と書きました。 "
                f"{url}"
            )
        return (
            "11月24日、Oriconは、ミュージックビデオが公開された、と書きました。 "
            f"{url}"
        )

    monkeypatch.setattr(
        "services.summary.weekly_public_comments._call_openai_comment",
        fake_llm,
    )

    out = enrich_public_topics_with_article_comments(
        topics,
        region="jp",
        week_mon=mon,
        week_sun=sun,
        limit=3,
        api_key="sk-test",
        model="gpt-4o-mini",
        search_fn=fake_search,
        fetch_fn=fake_fetch,
    )
    assert [t["title"] for t in out] == ["Good Film", "Also Good"]
    assert is_strong_article_comment(out[0]["comment"], region="jp")
    assert "news.example/film" in out[0]["comment"]


def test_enrich_keeps_topics_without_comment_when_not_required(monkeypatch):
    mon, sun = date(2026, 11, 23), date(2026, 11, 29)
    topics = [
        {"title": "Weak Only", "url": "https://www.google.com/search?q=w"},
        {"title": "Good Film", "url": "https://www.google.com/search?q=g"},
        {"title": "Also Bare", "url": "https://www.youtube.com/watch?v=2"},
    ]

    def fake_search(query, **kwargs):
        if "Good Film" in query:
            return [{"title": "Film news", "url": "https://news.example/film", "source": "CBC"}]
        return []

    def fake_fetch(url):
        if "film" in url:
            return url, "The film passed one hundred million dollars at the worldwide box office this week."
        return "", ""

    def fake_llm(**kwargs):
        return (
            "11月25日、CBCは、映画の世界興行収入が1億ドルを超えた、と書きました。 "
            f"{kwargs['article_url']}"
        )

    monkeypatch.setattr(
        "services.summary.weekly_public_comments._call_openai_comment",
        fake_llm,
    )

    out = enrich_public_topics_with_article_comments(
        topics,
        region="jp",
        week_mon=mon,
        week_sun=sun,
        limit=3,
        api_key="sk-test",
        model="gpt-4o-mini",
        search_fn=fake_search,
        fetch_fn=fake_fetch,
        require_comment=False,
    )
    assert [t["title"] for t in out] == ["Weak Only", "Good Film", "Also Bare"]
    assert "comment" not in out[0] or not out[0].get("comment")
    assert is_strong_article_comment(out[1]["comment"], region="jp")
    assert not out[2].get("comment")


def test_build_search_query_region():
    q = build_search_query("FUJI", region="jp", week_mon=date(2026, 11, 23), week_sun=date(2026, 11, 29))
    assert "FUJI" in q and "11月" in q
    q2 = build_search_query("GTA", region="us", week_mon=date(2026, 11, 23), week_sun=date(2026, 11, 29))
    assert q2 == "GTA"
    assert "2026-11-23" not in q2
    assert ".." not in q2


def test_unwrap_google_news_url_reads_query_param():
    wrapped = "https://news.google.com/rss/articles/abc?url=https%3A%2F%2Fexample.com%2Fstory"
    assert unwrap_google_news_url(wrapped) == "https://example.com/story"
    assert unwrap_google_news_url("https://example.com/story") == "https://example.com/story"


def test_unwrap_google_news_url_uses_batchexecute(monkeypatch):
    token = "CBMiTESTTOKEN"
    wrapped = f"https://news.google.com/rss/articles/{token}?oc=5"
    page_html = (
        f'<div data-n-a-id="{token}" data-n-a-ts="1798412298" '
        'data-n-a-sg="AcrgZTESTSIG"></div>'
    )

    class FakeRes:
        def __init__(self, *, url="", text="", ok=True):
            self.url = url
            self.text = text
            self.ok = ok
            self.status_code = 200 if ok else 500

    def fake_get(url, **kwargs):
        if "news.google.com/rss/articles/" in url:
            return FakeRes(url=url, text=page_html)
        raise AssertionError(f"unexpected GET {url}")

    def fake_post(url, **kwargs):
        assert "batchexecute" in url
        body = (
            ")]}'\n\n"
            '[["wrb.fr","Fbv4je","[\\"garturlres\\",\\"https://variety.com/story\\",1]",'
            'null,null,null,"generic"]]'
        )
        return FakeRes(url=url, text=body)

    monkeypatch.setattr(
        "services.summary.weekly_public_comments.requests.get", fake_get
    )
    monkeypatch.setattr(
        "services.summary.weekly_public_comments.requests.post", fake_post
    )
    assert unwrap_google_news_url(wrapped) == "https://variety.com/story"


def test_fetch_page_evidence_rejects_google_news_interstitial(monkeypatch):
    class FakeRes:
        url = "https://news.google.com/rss/articles/CBMiTEST"
        text = (
            "<html><head><meta property='og:description' "
            "content='Comprehensive up-to-date news coverage, aggregated from sources all over the world by Google News.' />"
            "</head><body><p>Comprehensive up-to-date news coverage, aggregated from sources all over the world by Google News.</p>"
            "</body></html>"
        )
        ok = True

    monkeypatch.setattr(
        "services.summary.weekly_public_comments.unwrap_google_news_url",
        lambda url: url,
    )
    monkeypatch.setattr(
        "services.summary.weekly_public_comments.requests.get",
        lambda *args, **kwargs: FakeRes(),
    )
    final, evidence = fetch_page_evidence(
        "https://news.google.com/rss/articles/CBMiTEST"
    )
    assert final == ""
    assert evidence == ""

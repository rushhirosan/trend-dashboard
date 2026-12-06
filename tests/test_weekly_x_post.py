"""週次 X 投稿案（note/Substack 由来）。"""

from pathlib import Path

from services.summary.weekly_x_post import (
    parse_public_post_topics,
    render_weekly_x_post,
    write_weekly_x_post,
)


NOTE_SAMPLE = """# note — 2026-W49

## 本文

先週のホットトピック3つ

1. Reactを使っているそこの学生エンジニア諸君、Spring Bootが何かすら知らずにエンジニアなんてできるのかい？（Qiita）

12月1日は3位です。

11月29日、Qiitaは、と書きました。 URL: https://qiita.com/Shiro_Shihi/items/2b8aadeed4377ead989b

2. 「 夜中にだけ出現する八百屋 」が舞台のホラーゲーム『 地獄怨恨 』（YouTube）

https://www.youtube.com/watch?v=OJWs7FtphUQ

3. 手書きをやめた途端、ブログが全部AI臭くなったあなたへ！ マシにする方法教えます（Qiita）

URL: https://qiita.com/minorun365/items/faa50b7662b86e1df29c

日々の順位はこちらです。 https://trends-dashboard.com/?utm_source=note&utm_medium=weekly&utm_campaign=2026-W49
"""

SUBSTACK_SAMPLE = """# Substack — 2026-W49

## Post

1. Passion Struck with John R. Miles (Podcast (US))

On Dec 1, Spreaker reported. URL: https://www.spreaker.com/podcast/passion-struck-with-john-r-miles--6958246?utm_source=listennotes.com

2. Google employees sound off on AI in schools (World News (US))

https://www.nbcnews.com/tech/tech-news/google-employees-sound-ai-schools-rcna612484

3. Lessons From Milton Hershey (World News (US))

https://townhall.com/news/amy-curtis/2026/11/30/mon-vip-hershey-and-business-kroker-n2687136

Daily ranks are here. https://trends-dashboard.com/us?utm_source=substack&utm_medium=weekly&utm_campaign=2026-W49
"""


def test_parse_public_post_topics_jp_strips_source_and_skips_dashboard():
    topics = parse_public_post_topics(NOTE_SAMPLE)
    assert len(topics) == 3
    assert topics[0]["source"] == "Qiita"
    assert "React" in topics[0]["title"]
    assert topics[0]["url"].startswith("https://qiita.com/")
    assert topics[1]["source"] == "YouTube"
    assert topics[1]["url"] == "https://www.youtube.com/watch?v=OJWs7FtphUQ"
    assert all("trends-dashboard.com" not in t["url"] for t in topics)


def test_parse_public_post_topics_en_halfwidth_source():
    topics = parse_public_post_topics(SUBSTACK_SAMPLE)
    assert len(topics) == 3
    assert topics[0]["source"] == "Podcast (US)"
    assert "utm_source" not in topics[0]["url"]
    assert "nbcnews.com" in topics[1]["url"]


def test_render_uses_halfwidth_parens_and_utm_x():
    from datetime import date

    jp = parse_public_post_topics(NOTE_SAMPLE)
    en = parse_public_post_topics(SUBSTACK_SAMPLE)
    text = render_weekly_x_post(
        stem="2026-W49",
        jp_topics=jp,
        en_topics=en,
        mon=date(2026, 11, 30),
        sun=date(2026, 12, 6),
    )
    assert "(Qiita)" in text
    assert "（Qiita）" not in text
    assert "utm_source=x" in text
    assert "utm_campaign=2026-W49" in text
    assert "先週のホット" in text
    assert "Hot topics" in text


def test_write_weekly_x_post_from_files(tmp_path: Path):
    weekly = tmp_path / "weekly"
    (weekly / "note").mkdir(parents=True)
    (weekly / "substack").mkdir(parents=True)
    (weekly / "note" / "2026-W49.md").write_text(NOTE_SAMPLE, encoding="utf-8")
    (weekly / "substack" / "2026-W49.md").write_text(SUBSTACK_SAMPLE, encoding="utf-8")
    out_dir = weekly / "x_post"

    path = write_weekly_x_post(
        "2026-W49", weekly_dir=weekly, out_dir=out_dir, force=True
    )
    assert path is not None
    assert path.is_file()
    body = path.read_text(encoding="utf-8")
    assert "X post — 2026-W49" in body
    assert "(Qiita)" in body
    assert "Passion Struck" in body


def test_write_weekly_x_post_noop_without_topics(tmp_path: Path):
    weekly = tmp_path / "weekly"
    (weekly / "note").mkdir(parents=True)
    (weekly / "note" / "2026-W49.md").write_text("# empty\n", encoding="utf-8")
    assert (
        write_weekly_x_post(
            "2026-W49",
            weekly_dir=weekly,
            out_dir=weekly / "x_post",
            force=True,
        )
        is None
    )

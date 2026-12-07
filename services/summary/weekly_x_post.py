"""週次 note / Substack から X 投稿案（トピック3＋ダッシュボード）を作る。

記事コメント・順位入れ替わりは出さない。括弧は半角。note/Substack 生成のあとで呼ぶ。
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

REPO_ROOT = Path(__file__).resolve().parents[2]
WEEKLY_DIR = REPO_ROOT / "docs" / "summaries" / "weekly"
X_POST_DIR = WEEKLY_DIR / "x_post"

_TOPIC_HEADING_RE = re.compile(r"(?m)^(\d+)\.\s+(.+)$")
_URL_RE = re.compile(r"https?://[^\s<>\]]+")
_SRC_FULLWIDTH_RE = re.compile(r"（([^）]+)）\s*$")
_DASHBOARD_HOST = "trends-dashboard.com"

# JP 貼り付けはソース無し・句読点で切る（無料枠向け）。EN はソース短名付き。
_JP_TITLE_MAX = 40
_JP_TITLE_MIN_CUT = 12
_EN_TITLE_MAX = 36
_EN_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def x_post_path(stem: str, *, base: Optional[Path] = None) -> Path:
    root = base if base is not None else X_POST_DIR
    return root / f"{stem}.md"


def note_path(stem: str, *, weekly_dir: Optional[Path] = None) -> Path:
    root = weekly_dir if weekly_dir is not None else WEEKLY_DIR
    return root / "note" / f"{stem}.md"


def substack_path(stem: str, *, weekly_dir: Optional[Path] = None) -> Path:
    root = weekly_dir if weekly_dir is not None else WEEKLY_DIR
    return root / "substack" / f"{stem}.md"


def mon_sun_from_stem(stem: str) -> Optional[tuple[date, date]]:
    m = re.match(r"^(\d{4})-W(\d{2})$", (stem or "").strip())
    if not m:
        return None
    year, week = int(m.group(1)), int(m.group(2))
    try:
        mon = date.fromisocalendar(year, week, 1)
    except ValueError:
        return None
    return mon, mon + timedelta(days=6)


def _split_heading(raw: str) -> tuple[str, str]:
    """``題（ソース）`` / ``Title (Source)`` → (title, source)。"""
    s = (raw or "").strip()
    m = _SRC_FULLWIDTH_RE.search(s)
    if m:
        return s[: m.start()].rstrip(), m.group(1).split(" · ", 1)[0].strip()
    if not s.endswith(")"):
        return s, ""
    depth = 0
    for i in range(len(s) - 1, -1, -1):
        ch = s[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            depth -= 1
            if depth == 0:
                if i == 0 or s[i - 1].isspace():
                    src = s[i + 1 : -1].strip()
                    return s[:i].rstrip(), src.split(" · ", 1)[0].strip()
                break
    return s, ""


def _short_label(title: str, *, limit: int) -> str:
    t = " ".join((title or "").split())
    if len(t) <= limit:
        return t
    return t[: max(1, limit - 1)].rstrip() + "…"


def _topic_url_from_block(block: str) -> str:
    for match in _URL_RE.finditer(block or ""):
        url = match.group(0).rstrip(").,;\"'")
        host = (urlparse(url).hostname or "").lower()
        if _DASHBOARD_HOST in host:
            continue
        return _strip_tracking_query(url)
    return ""


_TRACKING_QUERY_KEYS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
    }
)


def _strip_tracking_query(url: str) -> str:
    """X 用に utm 等の追跡クエリだけ落とす（YouTube の v= などは残す）。"""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if _DASHBOARD_HOST in host:
        return url
    if not parsed.query:
        return url
    kept = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_QUERY_KEYS
    ]
    query = urlencode(kept, doseq=True)
    return urlunparse(
        (parsed.scheme, parsed.netloc, parsed.path, parsed.params, query, "")
    )


def parse_public_post_topics(text: str) -> list[dict[str, str]]:
    """note / Substack 本文から ``[{title, source, url}, ...]``（最大3）。"""
    matches = list(_TOPIC_HEADING_RE.finditer(text or ""))
    out: list[dict[str, str]] = []
    for i, match in enumerate(matches):
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text or "")
        block = (text or "")[start:end]
        title, source = _split_heading(match.group(2))
        if not title:
            continue
        url = _topic_url_from_block(block)
        out.append({"title": title, "source": source, "url": url})
        if len(out) >= 3:
            break
    return out


def _jp_range_label(mon: date, sun: date) -> str:
    return f"{mon.month}/{mon.day}–{sun.month}/{sun.day}"


def _en_range_label(mon: date, sun: date) -> str:
    return (
        f"{_EN_MONTHS[mon.month - 1]} {mon.day}–"
        f"{_EN_MONTHS[sun.month - 1]} {sun.day}"
    )


def _dashboard_url(stem: str, *, region: str) -> str:
    if region == "us":
        return (
            "https://trends-dashboard.com/us"
            f"?utm_source=x&utm_medium=weekly&utm_campaign={stem}"
        )
    return (
        "https://trends-dashboard.com/"
        f"?utm_source=x&utm_medium=weekly&utm_campaign={stem}"
    )


def _short_source(source: str) -> str:
    """EN 貼り付け用にソース名を短く（半角括弧前提）。"""
    s = (source or "").strip()
    s = re.sub(r"\s*\((?:US|EN|JP)\)\s*$", "", s, flags=re.I).strip()
    aliases = {
        "World News": "News",
        "Podcast": "Podcast",
        "YouTube": "YouTube",
        "Qiita": "Qiita",
    }
    return aliases.get(s, s)


def _jp_paste_title(title: str) -> str:
    """日本語 X 用の短題。ソース無し。『！？、 で自然に切る（…は付けない）。"""
    t = re.sub(r"[ \t]+", " ", (title or "").strip())
    if not t:
        return ""
    # 長短に関わらず構造で切る（『地獄怨恨』前・！前・読点など）
    for sep in ("『", "！", "？", "、"):
        idx = t.find(sep)
        if idx < _JP_TITLE_MIN_CUT:
            continue
        candidate = t[:idx].rstrip()
        if len(candidate) <= _JP_TITLE_MAX:
            return candidate
    if len(t) <= _JP_TITLE_MAX:
        return t
    return t[:_JP_TITLE_MAX].rstrip()


def _line_with_source(title: str, source: str, *, limit: int) -> str:
    label = _short_label(" ".join((title or "").split()), limit=limit)
    src = _short_source(source)
    if src:
        return f"{label} ({src})"
    return label


def _paste_block_jp(
    topics: list[dict[str, str]], *, stem: str, mon: date, sun: date
) -> str:
    # 実測で入った型: 先週の3つ (M/D–M/D) / 題のみ / Re: + URL
    lines = [f"先週の{len(topics)}つ ({_jp_range_label(mon, sun)})"]
    for i, t in enumerate(topics, 1):
        lines.append(f"{i}. {_jp_paste_title(t['title'])}")
        url = (t.get("url") or "").strip()
        if url:
            lines.append(url)
    lines.append("Re:")
    lines.append(_dashboard_url(stem, region="jp"))
    return "\n".join(lines)


def _paste_block_en(
    topics: list[dict[str, str]], *, stem: str, mon: date, sun: date
) -> str:
    n = len(topics)
    head = (
        f"Hot topic ({_en_range_label(mon, sun)})"
        if n == 1
        else f"Hot topics ({_en_range_label(mon, sun)})"
    )
    lines = [head]
    for i, t in enumerate(topics, 1):
        lines.append(
            f"{i}. {_line_with_source(t['title'], t.get('source') or '', limit=_EN_TITLE_MAX)}"
        )
        url = (t.get("url") or "").strip()
        if url:
            lines.append(url)
    lines.append("Dashboard")
    lines.append(_dashboard_url(stem, region="us"))
    return "\n".join(lines)


def _md_ref_section(
    topics: list[dict[str, str]], *, heading: str, dash_label: str, dash_url: str
) -> str:
    lines = [f"### {heading}", ""]
    for i, t in enumerate(topics, 1):
        title = t["title"]
        src = (t.get("source") or "").strip()
        label = f"{title} ({src})" if src else title
        url = (t.get("url") or "").strip()
        if url:
            lines.append(f"{i}. [{label}]({url})")
        else:
            lines.append(f"{i}. {label}")
    lines.append("")
    lines.append(f"[{dash_label}]({dash_url})")
    return "\n".join(lines)


def render_weekly_x_post(
    *,
    stem: str,
    jp_topics: list[dict[str, str]],
    en_topics: list[dict[str, str]],
    mon: date,
    sun: date,
) -> str:
    """1ファイル分の Markdown（JP/EN の貼り付け用＋参照）。"""
    parts = [
        f"# X post — {stem}",
        "",
        f"対象週: {mon.isoformat()}（月）〜 {sun.isoformat()}（日）。",
        "",
        "note / Substack 生成後に自動作成。X は Markdown リンク非対応なので "
        "**「X貼り付け用」** をコピーする。",
        "",
        "---",
        "",
    ]
    if jp_topics:
        parts.extend(
            [
                "## 日本語（X貼り付け用）",
                "",
                "```",
                _paste_block_jp(jp_topics, stem=stem, mon=mon, sun=sun),
                "```",
                "",
            ]
        )
    if en_topics:
        parts.extend(
            [
                "## English（paste into X）",
                "",
                "```",
                _paste_block_en(en_topics, stem=stem, mon=mon, sun=sun),
                "```",
                "",
            ]
        )
    parts.extend(["---", "", "## 参照（Markdown ハイパーリンク）", ""])
    if jp_topics:
        parts.append(
            _md_ref_section(
                jp_topics,
                heading="日本語",
                dash_label="トレンドダッシュボード",
                dash_url=_dashboard_url(stem, region="jp"),
            )
        )
        parts.append("")
    if en_topics:
        parts.append(
            _md_ref_section(
                en_topics,
                heading="English",
                dash_label="Trends Dashboard",
                dash_url=_dashboard_url(stem, region="us"),
            )
        )
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def write_weekly_x_post(
    stem: str,
    *,
    weekly_dir: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    force: bool = True,
) -> Optional[Path]:
    """note / Substack があれば ``x_post/{stem}.md`` を書く。どちらも無ければ None。"""
    stem = (stem or "").strip()
    if not stem:
        return None
    bounds = mon_sun_from_stem(stem)
    if bounds is None:
        return None
    mon, sun = bounds

    note_text = ""
    sub_text = ""
    np = note_path(stem, weekly_dir=weekly_dir)
    sp = substack_path(stem, weekly_dir=weekly_dir)
    if np.is_file():
        try:
            note_text = np.read_text(encoding="utf-8")
        except OSError:
            note_text = ""
    if sp.is_file():
        try:
            sub_text = sp.read_text(encoding="utf-8")
        except OSError:
            sub_text = ""

    jp_topics = parse_public_post_topics(note_text)
    en_topics = parse_public_post_topics(sub_text)
    if not jp_topics and not en_topics:
        return None

    out = x_post_path(stem, base=out_dir)
    if out.exists() and not force:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    body = render_weekly_x_post(
        stem=stem,
        jp_topics=jp_topics,
        en_topics=en_topics,
        mon=mon,
        sun=sun,
    )
    out.write_text(body, encoding="utf-8")
    return out

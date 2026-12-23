"""サマリー Web ページ用: 日次・週次 Markdown からプレビュー/全文の構造を組み立てる。

方針（案1: ティーザー公開）:
- Web はプレビュー範囲のみ表示（日次=preview_lead/teaser＋動いた3つ、
  週次=流れ＋動いた話題各1＋カテゴリ別 top3）
- 全文（週次のマーケット・ホット・週内推移、日次のカテゴリ別など）はメール配信の領分なので、
  ここでは「ロックされたセクション見出し」だけを返し、本文は出さない。

原稿の読み込みは DB（summary_documents・GHA が毎朝 upsert）を優先し、
無ければリポジトリ内ファイル（deploy 時点のスナップショット）へフォールバック
する。イメージに残った保持期間超過ファイルを出さないよう、一覧・詳細とも
保持期間カットオフでフィルタする。

原稿の正本・保持・レビュー gate は docs/summaries/README.md を参照。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from markupsafe import Markup, escape

from services.summary import summary_store

JST = timezone(timedelta(hours=9))

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DAILY_DIR = _REPO_ROOT / "docs" / "summaries" / "daily"
_WEEKLY_DIR = _REPO_ROOT / "docs" / "summaries" / "weekly"
_DAILY_THUMB_DIR = _REPO_ROOT / "static" / "images" / "summaries" / "daily"

_DAILY_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WEEKLY_ID_RE = re.compile(r"^\d{4}-W\d{2}$")

# --- リージョン ---------------------------------------------------------
# JP は従来どおり docs/summaries/{daily,weekly}/ 直下、US は its us/ サブディレクトリ。
# URL も JP は /summaries/...、US は /us/summaries/... と接頭辞を付ける。
REGIONS = ("jp", "us")

_EN_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def _norm_region(region: Optional[str]) -> str:
    r = (region or "jp").strip().lower()
    return r if r in REGIONS else "jp"


def _daily_dir(region: str) -> Path:
    return _DAILY_DIR if region == "jp" else _DAILY_DIR / region


def _weekly_dir(region: str) -> Path:
    return _WEEKLY_DIR if region == "jp" else _WEEKLY_DIR / region


def _url_prefix(region: str) -> str:
    return "" if region == "jp" else f"/{region}"


# --- 原稿の読み込み（DB 優先・ファイル fallback） -----------------------

def _within_retention(kind: str, doc_id: str, *, today: Optional[date] = None) -> bool:
    """保持期間内の原稿か。イメージ焼き込みで残った古いファイルの表示を防ぐ。"""
    from services.snapshot_retention import (
        daily_summary_cutoff_business_day,
        weekly_summary_cutoff,
    )

    if kind == "daily":
        try:
            d = date.fromisoformat(doc_id)
        except ValueError:
            return False
        return d >= daily_summary_cutoff_business_day(today=today)
    monday = summary_store.weekly_monday(doc_id)
    if monday is None:
        return False
    return monday >= weekly_summary_cutoff(today=today)


def is_summary_retention_expired(
    kind: str, doc_id: str, *, today: Optional[date] = None
) -> bool:
    """形式が正しく、公開保持期間を過ぎているときだけ True。

    不正 ID は False（呼び出し側は通常どおり 404）。
    True のときは 410 Gone を返す想定（インデックス再滞留の防止）。
    """
    kind = (kind or "").strip().lower()
    if kind == "daily":
        if not _DAILY_DATE_RE.match(doc_id or ""):
            return False
        return not _within_retention("daily", doc_id, today=today)
    if kind == "weekly":
        if not _WEEKLY_ID_RE.match(doc_id or ""):
            return False
        return not _within_retention("weekly", doc_id, today=today)
    return False


def _doc_dir(kind: str, region: str) -> Path:
    return _daily_dir(region) if kind == "daily" else _weekly_dir(region)


def _read_doc(kind: str, region: str, doc_id: str) -> Optional[str]:
    """原稿本文を返す。DB（summary_documents）優先・リポジトリ内ファイル fallback。"""
    text = summary_store.get_document(kind, region, doc_id)
    if text is not None:
        return text
    path = _doc_dir(kind, region) / f"{doc_id}.md"
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


# 見出しの言語差を吸収するためのキーワード（JP/EN 両対応）。
# US 原稿は英語見出しで生成する想定だが、パーサはどちらでも拾えるようにする。
_ONE_LINER_KEYS = ("昨日の注目", "一行結論", "highlight", "takeaway", "bottom line")
_RISING_KEYS = ("いちばん動いた", "biggest movers", "movers")
_DAILY_GENERATORS = frozenset({"openai", "mechanical"})
_WEEKLY_GENERATORS = frozenset({"openai", "mechanical"})
_FLOW_KEYS = ("先週の流れ", "今週の流れ", "last week in review", "week in review")
_CATEGORY_KEYS = ("カテゴリ別", "category top3", "category top")
_JP_SUB_KEYS = ("日本", "Japan", "JP")
_US_SUB_KEYS = ("アメリカ", "US", "United States")


def _title_has(title: str, *keywords: str) -> bool:
    t = title.lower()
    return any(k.lower() in t for k in keywords)

# インライン Markdown（リンク・太字）だけを HTML 化する。原稿は AI 生成＋レビュー済みの
# 管理下コンテンツだが、念のため escape してからリンク/太字のみ復元する。
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")


def render_inline(text: str) -> Markup:
    """リンクと太字のみを安全に HTML 化する（ラベル内の ] にも耐える）。"""
    from services.summary.summary_markdown_email import iter_markdown_links

    raw = text or ""
    slots: list[Markup] = []
    pieces: list[str] = []
    pos = 0
    for start, end, label, url in iter_markdown_links(raw):
        pieces.append(raw[pos:start])
        if url.startswith(("http://", "https://")):
            slots.append(
                Markup(
                    f'<a href="{escape(url)}" target="_blank" rel="noopener nofollow">'
                    f"{escape(label)}</a>"
                )
            )
        else:
            slots.append(Markup(str(escape(label))))
        pieces.append(f"\x00L{len(slots) - 1}\x00")
        pos = end
    pieces.append(raw[pos:])
    interim = "".join(pieces)

    def _escape_with_slots(chunk: str) -> Markup:
        out: list[Markup | str] = []
        p = 0
        for m in re.finditer(r"\x00L(\d+)\x00", chunk):
            out.append(escape(chunk[p : m.start()]))
            out.append(slots[int(m.group(1))])
            p = m.end()
        out.append(escape(chunk[p:]))
        return Markup("").join(out)

    parts: list[Markup | str] = []
    pos = 0
    for m in _BOLD_RE.finditer(interim):
        parts.append(_escape_with_slots(interim[pos : m.start()]))
        parts.append(Markup(f"<strong>{escape(m.group(1))}</strong>"))
        pos = m.end()
    parts.append(_escape_with_slots(interim[pos:]))
    return Markup("").join(parts)


def _split_frontmatter(text: str) -> tuple[str, str]:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end >= 0:
            return text[3:end].strip("\n"), text[end + 4 :]
    return "", text


def _parse_frontmatter(fm: str) -> dict:
    out: dict = {}
    for line in fm.splitlines():
        m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        out[key] = value
    return out


def _parse_slots(fm: str) -> tuple[str, ...]:
    m = re.search(r"snapshot_slots_included:\s*\[(.*?)\]", fm)
    if not m:
        return ()
    return tuple(
        s.strip().strip('"').strip("'") for s in m.group(1).split(",") if s.strip()
    )


def _split_sections(body: str, prefix: str) -> list[tuple[str, str]]:
    """``prefix``（例 ``"## "``）で始まる見出し単位に分割する。"""
    sections: list[tuple[str, str]] = []
    title: Optional[str] = None
    buf: list[str] = []
    for line in body.splitlines():
        if line.startswith(prefix) and not line[len(prefix) :].startswith("#"):
            if title is not None:
                sections.append((title, "\n".join(buf)))
            title = line[len(prefix) :].strip()
            buf = []
        elif title is not None:
            buf.append(line)
    if title is not None:
        sections.append((title, "\n".join(buf)))
    return sections


def _find_section(sections: list[tuple[str, str]], *keywords: str) -> str:
    lowered = [k.lower() for k in keywords]
    for title, content in sections:
        t = title.lower()
        if any(k in t for k in lowered):
            return content
    return ""


def _clean_title(title: str) -> str:
    """見出しから日付サフィックス（``— 2026-07-11`` 等）だけを除く。

    週次の ``カテゴリ別 — 先週の top3`` のような説明サフィックスは残す。
    """
    return re.sub(r"\s*—\s*\d{4}[-/].*$", "", title).strip()


def _join_paragraph(content: str) -> str:
    lines = [l.strip() for l in content.splitlines() if l.strip() and not l.strip().startswith("#")]
    return " ".join(lines).strip()


def _split_sentences(text: str) -> list[str]:
    """句点「。」で文単位に分割（句点は各文末に残す）。長い一行結論を読みやすく改行するための表示用。"""
    s = (text or "").strip()
    if not s:
        return []
    return [part.strip() for part in re.split(r"(?<=。)", s) if part.strip()]


def _collect_topic_links(body: str) -> list[tuple[str, str]]:
    """本文全体の [ラベル](url) を集め、一行結論のリンク化に使う (ラベル, url) 一覧を返す。

    同じラベルは最初の URL を採用。長いラベルを優先マッチさせたいので長さ降順で返す。
    """
    from services.summary.summary_markdown_email import iter_markdown_links

    seen: dict[str, str] = {}
    for _s, _e, label, url in iter_markdown_links(body or ""):
        if not url.startswith(("http://", "https://")):
            continue
        label = label.strip()
        # 1文字ラベルは誤マッチしやすいので除外
        if len(label) >= 2 and label not in seen:
            seen[label] = url
    return sorted(seen.items(), key=lambda kv: len(kv[0]), reverse=True)


def _linkify(text: str, links: list[tuple[str, str]]) -> Markup:
    """text 中に現れる既知トピック名だけを安全にリンク化する（longest-match・全文 escape 済み）。"""
    if not text:
        return Markup("")
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        for label, url in links:
            if text.startswith(label, i):
                safe_url = str(escape(url))
                safe_label = str(escape(label))
                out.append(
                    f'<a href="{safe_url}" target="_blank" rel="noopener nofollow">{safe_label}</a>'
                )
                i += len(label)
                break
        else:
            out.append(str(escape(text[i])))
            i += 1
    return Markup("".join(out))


def _publishable(status: str, *, allow_draft: bool) -> bool:
    st = (status or "draft").strip().lower()
    if st == "approved":
        return True
    return allow_draft and st == "draft"


def _jp_date(d: date) -> str:
    return f"{d.year}年{d.month}月{d.day}日"


def _en_date(d: date) -> str:
    return f"{_EN_MONTHS[d.month - 1]} {d.day}, {d.year}"


def _iso_week_id(d: date) -> str:
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


# --- 日次 ---------------------------------------------------------------

def _parse_daily_rising(content: str) -> list[dict]:
    items: list[dict] = []
    cur: Optional[dict] = None
    for line in content.splitlines():
        s = line.strip()
        if not s:
            continue
        head = re.match(r"^\d+\.\s+(.*)$", s)
        if head:
            if cur:
                items.append(cur)
            link = re.match(r"^\[(.+?)\]\((.+?)\)（(.+)）$", head.group(1))
            if link:
                title, url, meta = link.group(1), link.group(2), link.group(3)
                _, _, evidence = meta.partition(" · ")
                cur = {
                    "title": title,
                    "title_html": render_inline(f"[{title}]({url})"),
                    # テンプレは source に「ソース · 順位推移」全体を出す
                    "source": meta,
                    "rank_evidence": evidence.strip() if evidence else "",
                    "note": "",
                }
            else:
                cur = {
                    "title": head.group(1),
                    "title_html": Markup(str(escape(head.group(1)))),
                    "source": "",
                    "rank_evidence": "",
                    "note": "",
                }
            continue
        note = re.match(r"^-\s*\*\*(?:補足|Note)\*\*[:：]\s*(.*)$", s)
        if note and cur is not None:
            cur["note"] = note.group(1).strip()
    if cur:
        items.append(cur)
    return items


def _rank_evidence_is_flat(evidence: str) -> bool:
    """一覧フォールバック用: 順位表記が一日中同じか。"""
    s = (evidence or "").strip()
    if not s:
        return False
    if "圏外" in s or re.search(r"\bout@", s, re.I):
        return False
    ranks = [int(n) for n in re.findall(r"(?:#)?(\d+)\s*(?:位|@)", s)]
    if not ranks:
        ranks = [int(n) for n in re.findall(r"(\d+)位", s)]
    return len(ranks) >= 2 and len(set(ranks)) == 1


def _looks_like_flat_sticky_lead(text: str) -> bool:
    """機械生成の「一日中同じニュース首位」リードか（一覧が連日同一になる典型）。"""
    s = (text or "").strip()
    if not s:
        return False
    # 「一日を通して上位」文言でも、括弧内が動いていれば sticky ではない
    m = re.search(r"[（(]([^）)]+)[）)]", s)
    evidence = m.group(1).strip() if m else ""
    if "一日を通して上位" in s:
        return _rank_evidence_is_flat(evidence) if evidence else True
    if s.startswith("News lead:") and evidence and _rank_evidence_is_flat(evidence):
        return True
    return False


def _clip_seo_text(text: str, limit: int = 155) -> str:
    s = " ".join((text or "").split())
    if len(s) <= limit:
        return s
    return s[: limit - 1].rstrip() + "…"


def _plain_topic_label(title: str, max_len: int = 28) -> str:
    t = " ".join((title or "").split())
    if not t:
        return ""
    if len(t) <= max_len:
        return t
    return t[: max_len - 1].rstrip() + "…"


def _daily_seo_topic_labels(rising: list[dict], *, limit: int = 2) -> list[str]:
    out: list[str] = []
    for item in rising or []:
        lab = _plain_topic_label(str(item.get("title") or ""))
        if lab:
            out.append(lab)
        if len(out) >= limit:
            break
    return out


def build_daily_seo_meta(
    *,
    region: str,
    display: str,
    one_liner: str,
    rising: list[dict],
) -> dict[str, str]:
    """日次ページの title / description（SERP・OG用）。画面 H1 は変えない。"""
    topics = _daily_seo_topic_labels(rising, limit=2)
    if region == "us":
        topic_bit = ", ".join(topics)
        if topic_bit:
            headline = f"Daily trends: {topic_bit} ({display})"
        else:
            headline = f"Daily trend brief {display}"
        title = f"{headline} | Trends Dashboard"
        desc = _clip_seo_text(
            f"Free U.S. trend brief for {display}. {(one_liner or '').strip()}"
        )
    else:
        topic_bit = "・".join(topics)
        if topic_bit:
            headline = f"日次: {topic_bit}（{display}）"
        else:
            headline = f"日次ブリーフ {display}"
        title = f"{headline} | トレンドダッシュボード"
        desc = _clip_seo_text(
            f"{display}のトレンドブリーフ（無料プレビュー）。{(one_liner or '').strip()}"
        )
    return {
        "seo_title": title,
        "seo_description": desc,
        "seo_headline": headline,
    }


def _weekly_seo_topic_labels(rising: Optional[dict], *, region: str) -> list[str]:
    out: list[str] = []
    order = (region, "us" if region == "jp" else "jp")
    for key in order:
        item = (rising or {}).get(key) if isinstance(rising, dict) else None
        if not item:
            continue
        lab = _plain_topic_label(str(item.get("title") or ""))
        if lab and lab not in out:
            out.append(lab)
        if len(out) >= 2:
            break
    return out


def build_weekly_seo_meta(
    *,
    region: str,
    iso_week: str,
    week_range: str,
    rising: Optional[dict],
) -> dict[str, str]:
    """週次ページの title / description（SERP・OG用）。画面 H1 は変えない。"""
    topics = _weekly_seo_topic_labels(rising, region=region)
    wr = (week_range or "").strip()
    if region == "us":
        topic_bit = ", ".join(topics)
        if topic_bit:
            headline = f"Weekly trends: {topic_bit} ({iso_week})"
        else:
            headline = f"Weekly trend brief {iso_week}"
        title = f"{headline} | Trends Dashboard"
        lead = wr or iso_week
        if topic_bit:
            desc = _clip_seo_text(
                f"Free weekly U.S. trend brief for {lead}. Highlights: {topic_bit}."
            )
        else:
            desc = _clip_seo_text(
                f"Weekly U.S. trend brief for {lead} (free preview). "
                "Notable topics and last week in review."
            )
    else:
        topic_bit = "・".join(topics)
        if topic_bit:
            headline = f"週次: {topic_bit}（{iso_week}）"
        else:
            headline = f"週次ブリーフ {iso_week}"
        title = f"{headline} | トレンドダッシュボード"
        lead = wr or iso_week
        if topic_bit:
            desc = _clip_seo_text(
                f"{lead} の週次トレンドブリーフ（無料プレビュー）。注目: {topic_bit}。"
            )
        else:
            desc = _clip_seo_text(
                f"{lead} の週次トレンドブリーフ（無料プレビュー）。"
                "注目トピックと先週の流れ。"
            )
    return {
        "seo_title": title,
        "seo_description": desc,
        "seo_headline": headline,
    }


def _one_liner_from_rising(rising: list[dict], *, region: str) -> str:
    """急上昇先頭から一覧・プレビュー用の1文を組み立てる。"""
    if not rising:
        return ""
    first = rising[0]
    title = str(first.get("title") or "").strip()
    if not title:
        return ""
    # 表示用に長すぎるタイトルは切る
    lab = title if len(title) <= 48 else title[:47].rstrip() + "…"
    ev = str(first.get("rank_evidence") or "").strip()
    if region == "us":
        if ev:
            return f"Biggest highlight: 「{lab}」 ({ev})."
        return f"Biggest highlight: 「{lab}」."
    if ev:
        return f"「{lab}」が大きく動いた（{ev}）。"
    return f"「{lab}」が大きく動いた。"


_THUMB_SUFFIXES = (".jpg", ".jpeg", ".png")


def daily_thumb_path(business_day: str, region: str = "jp") -> Optional[Path]:
    """ディスク上の日次サムネ。jpg を優先し、生成分の png も見る。"""
    region = _norm_region(region)
    if not _DAILY_DATE_RE.match(business_day or ""):
        return None
    for suffix in _THUMB_SUFFIXES:
        path = _DAILY_THUMB_DIR / region / f"{business_day}{suffix}"
        if path.is_file():
            return path
    return None


def daily_thumb_filename(business_day: str, region: str = "jp") -> Optional[str]:
    """日次サムネの static 相対パス。ファイルが無い日は None。"""
    path = daily_thumb_path(business_day, region)
    if path is None:
        return None
    region = _norm_region(region)
    return f"images/summaries/daily/{region}/{path.name}"


def daily_thumb_url(business_day: str, region: str = "jp") -> Optional[str]:
    """一覧と詳細が使うサムネ URL。ファイルか DB のどちらかにあれば返す。"""
    region = _norm_region(region)
    if not _DAILY_DATE_RE.match(business_day or ""):
        return None
    has_file = daily_thumb_path(business_day, region) is not None
    has_db = False if has_file else bool(summary_store.has_thumb("daily", region, business_day))
    if not has_file and not has_db:
        return None
    return f"{_url_prefix(region)}/summaries/daily/{business_day}/thumb"


def read_daily_thumb(business_day: str, region: str = "jp") -> Optional[tuple[bytes, str]]:
    """公開用の画像バイト。DB を優先し、無ければ static ファイル。"""
    region = _norm_region(region)
    if not _DAILY_DATE_RE.match(business_day or ""):
        return None
    stored = summary_store.get_thumb("daily", region, business_day)
    if stored:
        return stored
    path = daily_thumb_path(business_day, region)
    if path is None:
        return None
    content_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    try:
        return path.read_bytes(), content_type
    except OSError:
        return None


def load_daily_page(
    date_str: str, *, region: str = "jp", allow_draft: bool = False
) -> Optional[dict]:
    region = _norm_region(region)
    if not _DAILY_DATE_RE.match(date_str or ""):
        return None
    if not _within_retention("daily", date_str):
        return None
    text = _read_doc("daily", region, date_str)
    if text is None:
        return None
    fm, body = _split_frontmatter(text)
    meta = _parse_frontmatter(fm)
    if meta.get("generator") not in _DAILY_GENERATORS:
        return None
    status = meta.get("status", "draft")
    if not _publishable(status, allow_draft=allow_draft):
        return None
    try:
        business_day = date.fromisoformat(meta.get("business_day") or date_str)
    except ValueError:
        return None

    sections = _split_sections(body, "## ")
    one_liner = _join_paragraph(_find_section(sections, *_ONE_LINER_KEYS))
    rising = _parse_daily_rising(_find_section(sections, *_RISING_KEYS))
    if not one_liner.strip():
        one_liner = str(meta.get("preview_lead") or meta.get("teaser") or "").strip()
        # フラットなニュース首位リードは日次一覧が連日同一になるので、急上昇先頭へ寄せる
        if _looks_like_flat_sticky_lead(one_liner) and rising:
            alt = _one_liner_from_rising(rising, region=region)
            if alt:
                one_liner = alt
    # 本文中のリンクを対応表にして、一行結論のトピック名にリンクを張る
    topic_links = _collect_topic_links(body)
    one_liner_sentences = [_linkify(s, topic_links) for s in _split_sentences(one_liner)]
    locked = [
        _clean_title(title)
        for title, _ in sections
        if not _title_has(title, *_ONE_LINER_KEYS, *_RISING_KEYS)
    ]

    week_id = _iso_week_id(business_day)
    display = _daily_display(business_day.isoformat(), region)
    seo = build_daily_seo_meta(
        region=region,
        display=display,
        one_liner=one_liner,
        rising=rising,
    )
    return {
        "kind": "daily",
        "region": region,
        "business_day": business_day.isoformat(),
        "business_day_display": display,
        "generated_at": meta.get("generated_at", ""),
        "status": status,
        "slots": list(_parse_slots(fm) or ("07", "13", "19", "01")),
        "one_liner": one_liner,
        "one_liner_sentences": one_liner_sentences,
        "thumb_file": daily_thumb_filename(business_day.isoformat(), region),
        "thumb_url": daily_thumb_url(business_day.isoformat(), region),
        "rising": rising,
        "locked_sections": locked,
        "week_id": week_id,
        "week_available": weekly_available(week_id, region=region, allow_draft=allow_draft),
        **seo,
    }


# --- 週次 ---------------------------------------------------------------

def _parse_weekly_topic_item_at(lines: list[str], index: int) -> Optional[dict]:
    s = lines[index].strip()
    m = re.match(r"^\d+\.\s+\[(.+?)\]\((.+?)\)（(.+)）\s*$", s)
    if not m:
        return None
    title, url, source = m.group(1), m.group(2), m.group(3)
    move = ""
    for nxt in lines[index + 1 :]:
        ns = nxt.strip()
        if ns.startswith(">"):
            move = ns.lstrip(">").strip()
            break
        if re.match(r"^\d+\.", ns) or ns.startswith("#"):
            break
    return {
        "title": title,
        "title_html": render_inline(f"[{title}]({url})"),
        "source": source,
        "move_html": render_inline(move),
    }


def _parse_weekly_rising_item(content: str) -> Optional[dict]:
    lines = content.splitlines()
    for i, _line in enumerate(lines):
        item = _parse_weekly_topic_item_at(lines, i)
        if item:
            return item
    return None


def _parse_weekly_category_groups(content: str) -> list[dict]:
    """週次カテゴリ別 top3 を見出し単位で返す。"""
    groups: list[dict] = []
    for title, body in _split_sections(content, "#### "):
        items: list[dict] = []
        lines = body.splitlines()
        for i, _line in enumerate(lines):
            item = _parse_weekly_topic_item_at(lines, i)
            if item:
                items.append(item)
        if items:
            groups.append({"name": _clean_title(title), "items": items})
    return groups


def load_weekly_page(
    week_id: str, *, region: str = "jp", allow_draft: bool = False
) -> Optional[dict]:
    region = _norm_region(region)
    if not _WEEKLY_ID_RE.match(week_id or ""):
        return None
    if not _within_retention("weekly", week_id):
        return None
    text = _read_doc("weekly", region, week_id)
    if text is None:
        return None
    fm, body = _split_frontmatter(text)
    meta = _parse_frontmatter(fm)
    if meta.get("generator") not in _WEEKLY_GENERATORS:
        return None
    status = meta.get("status", "draft")
    if not _publishable(status, allow_draft=allow_draft):
        return None

    sections = _split_sections(body, "## ")
    flow_section = _find_section(sections, *_FLOW_KEYS)
    flow_subs = _split_sections(flow_section, "### ")
    if flow_subs:
        flow = {
            "jp": render_inline(_join_paragraph(_find_section(flow_subs, *_JP_SUB_KEYS))),
            "us": render_inline(_join_paragraph(_find_section(flow_subs, *_US_SUB_KEYS))),
        }
    else:
        # 単一地域ファイル: 「先週の流れ」直下に本文（### なし）
        content = render_inline(_join_paragraph(flow_section))
        flow = {
            "jp": content if region == "jp" else Markup(""),
            "us": content if region == "us" else Markup(""),
        }
    if not _join_paragraph(flow_section).strip():
        preview = str(meta.get("preview_lead") or meta.get("teaser") or "").strip()
        if preview:
            content = render_inline(preview)
            flow = {
                "jp": content if region == "jp" else Markup(""),
                "us": content if region == "us" else Markup(""),
            }

    rising_section = _find_section(sections, *_RISING_KEYS)
    rising_subs = _split_sections(rising_section, "### ")
    if rising_subs:
        rising = {
            "jp": _parse_weekly_rising_item(_find_section(rising_subs, *_JP_SUB_KEYS)),
            "us": _parse_weekly_rising_item(_find_section(rising_subs, *_US_SUB_KEYS)),
        }
    else:
        item = _parse_weekly_rising_item(rising_section)
        rising = {
            "jp": item if region == "jp" else None,
            "us": item if region == "us" else None,
        }

    categories = _parse_weekly_category_groups(
        _find_section(sections, *_CATEGORY_KEYS)
    )

    locked = [
        _clean_title(title)
        for title, _ in sections
        if not _title_has(title, *_FLOW_KEYS, *_RISING_KEYS, *_CATEGORY_KEYS)
    ]

    iso_week = meta.get("iso_week", week_id)
    week_range = meta.get("week_range_jst") or meta.get("week_range", "")
    seo = build_weekly_seo_meta(
        region=region,
        iso_week=iso_week,
        week_range=week_range,
        rising=rising,
    )
    return {
        "kind": "weekly",
        "region": region,
        "iso_week": iso_week,
        "week_range": week_range,
        "generated_at": meta.get("generated_at", ""),
        "status": status,
        "flow": flow,
        "rising": rising,
        "categories": categories,
        "locked_sections": locked,
        **seo,
    }


def weekly_available(
    week_id: str, *, region: str = "jp", allow_draft: bool = False
) -> bool:
    region = _norm_region(region)
    if not _WEEKLY_ID_RE.match(week_id or ""):
        return False
    if not _within_retention("weekly", week_id):
        return False
    text = _read_doc("weekly", region, week_id)
    if text is None:
        return False
    fm, _ = _split_frontmatter(text)
    meta = _parse_frontmatter(fm)
    if meta.get("generator") not in _WEEKLY_GENERATORS:
        return False
    return _publishable(meta.get("status", "draft"), allow_draft=allow_draft)


# --- 一覧（sitemap 用） -------------------------------------------------

def list_published_daily(
    *, region: str = "jp", allow_draft: bool = False
) -> list[tuple[str, datetime]]:
    """公開可能な日次 (date_str, lastmod) を新しい順で返す。"""
    return _list_published("daily", _norm_region(region), allow_draft=allow_draft)


def list_published_weekly(
    *, region: str = "jp", allow_draft: bool = False
) -> list[tuple[str, datetime]]:
    return _list_published("weekly", _norm_region(region), allow_draft=allow_draft)


def _weekly_display(week_id: str, region: str = "jp") -> str:
    """``2026-W28`` → JP: ``2026年 第28週`` / US: ``2026 · Week 28``。"""
    m = _WEEKLY_ID_RE.match(week_id or "")
    if not m:
        return week_id
    year, week = week_id.split("-W")
    if region == "us":
        return f"{year} · Week {int(week)}"
    return f"{year}年 第{int(week)}週"


def _daily_display(date_str: str, region: str = "jp") -> str:
    try:
        d = date.fromisoformat(date_str)
    except ValueError:
        return date_str
    return _en_date(d) if region == "us" else _jp_date(d)


def _neighbor_ids(ids: list[str], current_id: str) -> tuple[Optional[str], Optional[str]]:
    """新しい順に並んだ ID 一覧から (older, newer) を返す。current が無ければ (None, None)。"""
    if current_id not in ids:
        return None, None
    idx = ids.index(current_id)
    newer = ids[idx - 1] if idx > 0 else None
    older = ids[idx + 1] if idx + 1 < len(ids) else None
    return older, newer


def daily_neighbors(
    date_str: str, *, region: str = "jp", allow_draft: bool = False
) -> dict:
    """指定日の前後（保持期間内に公開されている隣接分のみ）を返す。

    older = より古い日付 / newer = より新しい日付。欠けている日は飛ばして
    「実際に閲覧できる隣接分」を指すので、連続した暦日とは限らない。
    """
    region = _norm_region(region)
    pfx = _url_prefix(region)
    ids = [d for d, _ in list_published_daily(region=region, allow_draft=allow_draft)]
    older_id, newer_id = _neighbor_ids(ids, date_str)

    def _mk(i: Optional[str]) -> Optional[dict]:
        if not i:
            return None
        return {"id": i, "display": _daily_display(i, region), "url": f"{pfx}/summaries/daily/{i}"}

    return {"older": _mk(older_id), "newer": _mk(newer_id)}


def weekly_neighbors(
    week_id: str, *, region: str = "jp", allow_draft: bool = False
) -> dict:
    """指定週の前後（保持期間内に公開されている隣接分のみ）を返す。"""
    region = _norm_region(region)
    pfx = _url_prefix(region)
    ids = [w for w, _ in list_published_weekly(region=region, allow_draft=allow_draft)]
    older_id, newer_id = _neighbor_ids(ids, week_id)

    def _mk(i: Optional[str]) -> Optional[dict]:
        if not i:
            return None
        return {"id": i, "display": _weekly_display(i, region), "url": f"{pfx}/summaries/weekly/{i}"}

    return {"older": _mk(older_id), "newer": _mk(newer_id)}


def build_summary_index(*, region: str = "jp", allow_draft: bool = False) -> dict:
    """一覧ページ用に、公開中の日次・週次サマリーの見出し情報を新しい順で返す。

    保持期間（日次10日・週次90日が既定）を過ぎた原稿はファイルごと削除されるため、
    ここに並ぶのは「いま閲覧できる直近分」だけ。制限は呼び出し側で明示する。
    """
    region = _norm_region(region)
    pfx = _url_prefix(region)
    daily: list[dict] = []
    for date_str, _ in list_published_daily(region=region, allow_draft=allow_draft):
        page = load_daily_page(date_str, region=region, allow_draft=allow_draft)
        if not page:
            continue
        daily.append(
            {
                "id": date_str,
                "display": page["business_day_display"],
                "one_liner": page["one_liner"],
                "thumb_file": page.get("thumb_file") or "",
                "thumb_url": page.get("thumb_url") or "",
                "url": f"{pfx}/summaries/daily/{date_str}",
            }
        )

    weekly: list[dict] = []
    for week_id, _ in list_published_weekly(region=region, allow_draft=allow_draft):
        page = load_weekly_page(week_id, region=region, allow_draft=allow_draft)
        if not page:
            continue
        weekly.append(
            {
                "id": week_id,
                "display": _weekly_display(week_id, region),
                "week_range": page.get("week_range", ""),
                "url": f"{pfx}/summaries/weekly/{week_id}",
            }
        )

    return {"daily": daily, "weekly": weekly}


def _list_published(
    kind: str, region: str, *, allow_draft: bool
) -> list[tuple[str, datetime]]:
    """公開可能な原稿 (doc_id, lastmod) を新しい順で返す。

    リポジトリ内ファイルと DB の候補を集め、同じ ID は DB を優先する
    （``_read_doc`` と同じ優先順位）。保持期間外は表示しない。
    """
    id_re = _DAILY_DATE_RE if kind == "daily" else _WEEKLY_ID_RE
    directory = _doc_dir(kind, region)

    entries: dict[str, tuple[str, datetime]] = {}
    if directory.is_dir():
        for path in directory.glob("*.md"):
            stem = path.stem
            if not id_re.match(stem):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=JST)
            entries[stem] = (text, mtime)
    for doc_id, body, updated_at in summary_store.list_documents(kind, region):
        if not id_re.match(doc_id):
            continue
        entries[doc_id] = (body, updated_at)

    out: list[tuple[str, datetime]] = []
    for doc_id, (text, lastmod) in entries.items():
        if not _within_retention(kind, doc_id):
            continue
        fm, _ = _split_frontmatter(text)
        meta = _parse_frontmatter(fm)
        if meta.get("generator") not in _DAILY_GENERATORS:
            continue
        if not _publishable(meta.get("status", "draft"), allow_draft=allow_draft):
            continue
        out.append((doc_id, lastmod))
    out.sort(key=lambda t: t[0], reverse=True)
    return out

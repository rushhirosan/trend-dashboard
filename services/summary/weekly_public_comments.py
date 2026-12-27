"""note / Substack 用: 同週の公開記事を探し、skill 形式のコメント段落を LLM で書く。

機械生成の順位段落はそのまま。観測 URL の og 要旨だけでは不足なため、
Google News RSS で候補を取り、ページ本文を根拠に1段落だけ生成する。
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, quote, quote_plus, unquote, urlparse

import requests

from utils.logger_config import get_logger

logger = get_logger(__name__)

OPENAI_URL = "https://api.openai.com/v1/chat/completions"
_USER_AGENT = "trend-dashboard-weekly-comments/1.0"
_GOOGLE_NEWS_BATCHEXECUTE_URL = (
    "https://news.google.com/_/DotsSplashUi/data/batchexecute"
)
# garturlreq の固定枠。可変なのは記事ID・timestamp・signature だけ。
_GOOGLE_NEWS_RPC_PARAMS = (
    '[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
    '"X","X",1,[1,1,1],1,1,null,0,0,null,0]'
)
_GOOGLE_NEWS_PARAM_RE = re.compile(
    r"<[^>]*?data-n-a-sg=\"(?P<sg>[^\"]+)\"[^>]*?data-n-a-ts=\"(?P<ts>[^\"]+)\"[^>]*?>"
    r"|<[^>]*?data-n-a-ts=\"(?P<ts2>[^\"]+)\"[^>]*?data-n-a-sg=\"(?P<sg2>[^\"]+)\"[^>]*?>"
)
_WEAK_HOSTS = (
    "google.com",
    "www.google.com",
    "youtube.com",
    "www.youtube.com",
    "youtu.be",
    "books.rakuten.co.jp",
    "item.rakuten.co.jp",
    "www.amazon.",
    "amazon.co.jp",
    "amazon.com",
    "open.spotify.com",
    "www.themoviedb.org",
    "wikipedia.org",
)


def openai_api_key() -> str:
    return (os.getenv("OPENAI_API_KEY") or os.getenv("OPEN_API_KEY") or "").strip()


def article_comments_enabled() -> bool:
    flag = (os.getenv("WEEKLY_PUBLIC_ARTICLE_COMMENTS") or "true").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    return bool(openai_api_key())


def is_strong_article_comment(comment: str, *, region: str) -> bool:
    """Cursor skill / 手仕上げと同型のコメントか。"""
    text = (comment or "").strip()
    if len(text) < 48:
        return False
    if not re.search(r"https?://", text):
        return False
    if region == "us":
        return bool(
            re.search(
                r"\breported that\b|\bwrote that\b|\bwrites that\b|\bsaid that\b",
                text,
                re.I,
            )
        )
    return ("と書きました" in text) or ("と書いています" in text)


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def observation_url_is_weak(url: str) -> bool:
    host = _host(url)
    if not host:
        return True
    for frag in _WEAK_HOSTS:
        if frag in host or host.endswith(frag.lstrip(".")):
            return True
    return False


def _clip(text: str, max_chars: int = 3500) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[:max_chars].rstrip() + "…"


def extract_page_evidence(html: str) -> str:
    """og/description と本文っぽい断片を根拠テキストにする。"""
    import html as html_lib

    chunks: List[str] = []
    for pattern in (
        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']',
        r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:description["\']',
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)',
    ):
        m = re.search(pattern, html, re.I)
        if m:
            chunks.append(html_lib.unescape(m.group(1)))
    paras = re.findall(r"<p[^>]*>(.*?)</p>", html[:200_000], flags=re.I | re.S)
    for raw in paras[:8]:
        plain = re.sub(r"<[^>]+>", " ", raw)
        plain = html_lib.unescape(re.sub(r"\s+", " ", plain)).strip()
        if len(plain) >= 40:
            chunks.append(plain)
    return _clip(" ".join(chunks))


def _google_news_article_token(url: str) -> str:
    """news.google.com の /articles/ /rss/articles/ /read/ から記事トークンを取る。"""
    try:
        parsed = urlparse(url)
    except Exception:
        return ""
    host = (parsed.hostname or "").lower()
    if host != "news.google.com":
        return ""
    parts = [p for p in (parsed.path or "").split("/") if p]
    if len(parts) >= 2 and parts[-2] in ("articles", "read"):
        return parts[-1]
    return ""


def _parse_google_news_decode_params(html: str) -> Optional[Tuple[str, str]]:
    """記事ページから (signature, timestamp) を取る。同じ要素上の対だけ使う。"""
    match = _GOOGLE_NEWS_PARAM_RE.search(html or "")
    if not match:
        return None
    signature = match.group("sg") or match.group("sg2")
    timestamp = match.group("ts") or match.group("ts2")
    if signature and timestamp:
        return signature, timestamp
    return None


def _decode_google_news_batchexecute(token: str, signature: str, timestamp: str) -> str:
    """Google News の batchexecute で記事トークンを出版社URLに戻す。"""
    rpc_inner = f'["garturlreq",{_GOOGLE_NEWS_RPC_PARAMS},"{token}",{timestamp},"{signature}"]'
    body = "f.req=" + quote(json.dumps([[["Fbv4je", rpc_inner, None, "generic"]]]))
    res = requests.post(
        _GOOGLE_NEWS_BATCHEXECUTE_URL,
        data=body,
        timeout=12,
        headers={
            "User-Agent": _USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        },
    )
    if not res.ok:
        return ""
    text = res.text or ""
    payload_text = text.split("\n\n", 1)[1] if "\n\n" in text else text
    try:
        frames = json.loads(payload_text)
    except (json.JSONDecodeError, TypeError, ValueError):
        frames = None
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("[["):
                try:
                    frames = json.loads(line)
                    break
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue
    if not isinstance(frames, list):
        return ""
    for frame in frames:
        if not (isinstance(frame, list) and len(frame) > 2 and frame[0] == "wrb.fr"):
            continue
        raw = frame[2]
        if not isinstance(raw, str) or not raw:
            continue
        try:
            decoded = json.loads(raw)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if (
            isinstance(decoded, list)
            and len(decoded) > 1
            and isinstance(decoded[1], str)
            and decoded[1].startswith("http")
            and "news.google.com" not in decoded[1]
        ):
            return decoded[1]
    return ""


def unwrap_google_news_url(url: str) -> str:
    """news.google.com のリダイレクトURLから実記事URLを拾う（取れなければ元URL）。"""
    if "news.google.com" not in (url or ""):
        return url
    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        for key in ("url", "q"):
            vals = qs.get(key) or []
            if vals and str(vals[0]).startswith("http"):
                return unquote(str(vals[0]))
        token = _google_news_article_token(url)
        if token:
            page = requests.get(
                f"https://news.google.com/rss/articles/{token}?hl=en-US&gl=US&ceid=US:en",
                timeout=12,
                headers={"User-Agent": _USER_AGENT},
                allow_redirects=True,
            )
            final = str(page.url or "").strip()
            if final.startswith("http") and "news.google.com" not in final:
                return final
            params = _parse_google_news_decode_params(page.text or "")
            if params:
                decoded = _decode_google_news_batchexecute(token, params[0], params[1])
                if decoded:
                    return decoded
        # 旧来の Location 追従。今の /rss/articles/ はここで解決しないことが多い。
        res = requests.get(
            url,
            timeout=12,
            headers={"User-Agent": _USER_AGENT},
            allow_redirects=True,
        )
        final = str(res.url or "").strip()
        if final.startswith("http") and "news.google.com" not in final:
            return final
    except requests.RequestException:
        pass
    return url


def parse_google_news_rss(
    xml_text: str,
    *,
    week_mon: date,
    week_sun: date,
) -> List[Dict[str, str]]:
    """RSS item を同週（前後1日余裕）に絞って返す。"""
    out: List[Dict[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    start = datetime.combine(week_mon - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    end = datetime.combine(week_sun + timedelta(days=1), datetime.max.time(), tzinfo=timezone.utc)
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        source = (item.findtext("source") or "").strip()
        if not title or not link:
            continue
        pub: Optional[datetime] = None
        if pub_raw:
            try:
                pub = parsedate_to_datetime(pub_raw)
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError, IndexError):
                pub = None
        if pub is not None and (pub < start or pub > end):
            continue
        out.append(
            {
                "title": title,
                "url": link,
                "source": source,
                "pubDate": pub_raw,
            }
        )
    return out


def search_google_news(
    query: str,
    *,
    region: str,
    week_mon: date,
    week_sun: date,
    timeout: int = 15,
) -> List[Dict[str, str]]:
    if region == "us":
        hl, gl, ceid = "en-US", "US", "US:en"
    else:
        hl, gl, ceid = "ja", "JP", "JP:ja"
    url = (
        "https://news.google.com/rss/search?"
        f"q={quote_plus(query)}&hl={hl}&gl={gl}&ceid={ceid}"
    )
    try:
        res = requests.get(url, timeout=timeout, headers={"User-Agent": _USER_AGENT})
        if not res.ok:
            logger.warning("Google News RSS HTTP %s for %r", res.status_code, query[:80])
            return []
        return parse_google_news_rss(res.text, week_mon=week_mon, week_sun=week_sun)
    except requests.RequestException as e:
        logger.warning("Google News RSS failed for %r: %s", query[:80], e)
        return []


def fetch_page_evidence(url: str, *, timeout: int = 12) -> Tuple[str, str]:
    """(final_url, evidence_text)。失敗時は ("", "")。"""
    if not url.startswith(("http://", "https://")):
        return "", ""
    target = unwrap_google_news_url(url)
    try:
        res = requests.get(
            target,
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT},
            allow_redirects=True,
        )
        if not res.ok:
            return "", ""
        final = str(res.url or target).strip()
        if "news.google.com" in final:
            # 中継ページの案内文を記事根拠にしない
            return "", ""
        evidence = extract_page_evidence(res.text or "")
        return final, evidence
    except requests.RequestException:
        return "", ""


def _topic_label(topic: Dict[str, Any]) -> str:
    return str(topic.get("title") or topic.get("label") or "").strip()


def _topic_url(topic: Dict[str, Any]) -> str:
    return str(topic.get("url") or topic.get("link") or "").strip()


def build_search_query(title: str, *, region: str, week_mon: date, week_sun: date) -> str:
    title = (title or "").strip()
    if region == "us":
        # Google News RSS は ISO の 2026-12-21..2026-12-27 を解釈せず0件になる。
        # 同週判定は parse_google_news_rss の pubDate フィルタに任せる。
        return title
    return f"{title} {week_mon.month}月"


def _jp_date_label(d: date) -> str:
    weekdays = "月火水木金土日"
    return f"{d.month}月{d.day}日"


def _call_openai_comment(
    *,
    region: str,
    topic_title: str,
    article_url: str,
    outlet: str,
    evidence: str,
    week_mon: date,
    week_sun: date,
    api_key: str,
    model: str,
) -> str:
    if region == "us":
        system = (
            "You write one factual comment paragraph for a weekly trends post. "
            "Use ONLY the provided article evidence. Do not invent facts or explain "
            "why it trended. Output one paragraph ending with the article URL. "
            "Format: On MONTH DAY, OUTLET reported that …. URL"
        )
        user = (
            f"Topic: {topic_title}\n"
            f"Observation week (JST): {week_mon.isoformat()}–{week_sun.isoformat()}\n"
            f"Preferred outlet name: {outlet or 'the outlet'}\n"
            f"Article URL: {article_url}\n"
            f"Evidence:\n{evidence}\n\n"
            "Write one English paragraph only."
        )
    else:
        system = (
            "あなたは週次トレンド記事用のコメントを1段落だけ書く。根拠テキストに書いてあることだけ。"
            "順位の理由や推測は書かない。出力は1段落のみで、末尾に記事URLを付ける。"
            "形式: 日付、媒体は、〜と書きました。〜とも書いています。 URL"
        )
        user = (
            f"話題: {topic_title}\n"
            f"対象週 (JST): {week_mon.isoformat()}〜{week_sun.isoformat()}\n"
            f"媒体名の候補: {outlet or '報道'}\n"
            f"記事URL: {article_url}\n"
            f"根拠:\n{evidence}\n\n"
            "日本語で1段落だけ書いてください。"
        )
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.2,
        "max_tokens": 400,
    }
    r = requests.post(
        OPENAI_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=body,
        timeout=90,
    )
    if not r.ok:
        raise RuntimeError(f"OpenAI HTTP {r.status_code}: {r.text[:800]}")
    data = r.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("OpenAI empty choices")
    content = str((choices[0].get("message") or {}).get("content") or "").strip()
    content = content.strip().strip('"').strip()
    if article_url and article_url not in content:
        content = f"{content} {article_url}".strip()
    return content


def try_comment_for_topic(
    topic: Dict[str, Any],
    *,
    region: str,
    week_mon: date,
    week_sun: date,
    api_key: str,
    model: str,
    search_fn: Callable[..., List[Dict[str, str]]] = search_google_news,
    fetch_fn: Callable[..., Tuple[str, str]] = fetch_page_evidence,
) -> Optional[str]:
    """成功時は skill 形式コメント。失敗時 None（呼び出し側が次候補へ）。"""
    title = _topic_label(topic)
    if not title:
        return None
    obs = _topic_url(topic)
    candidates: List[Dict[str, str]] = []

    # 観測URLが記事っぽいときは先に試す
    if obs and not observation_url_is_weak(obs):
        candidates.append({"title": title, "url": obs, "source": "", "pubDate": ""})

    query = build_search_query(title, region=region, week_mon=week_mon, week_sun=week_sun)
    for hit in search_fn(query, region=region, week_mon=week_mon, week_sun=week_sun)[:5]:
        candidates.append(hit)

    seen: set[str] = set()
    for hit in candidates:
        raw_url = str(hit.get("url") or "").strip()
        if not raw_url or raw_url in seen:
            continue
        seen.add(raw_url)
        final_url, evidence = fetch_fn(raw_url)
        if not final_url or len(evidence) < 60:
            continue
        if observation_url_is_weak(final_url) and "wikipedia.org" in _host(final_url):
            # Wikipedia は要約になりやすいのでニュースが無いとき以外は避ける
            if len(candidates) > 1:
                continue
        outlet = str(hit.get("source") or "").strip()
        if not outlet:
            outlet = _host(final_url).replace("www.", "").split(".")[0]
            outlet = outlet.upper() if region == "us" and len(outlet) <= 4 else outlet
        try:
            comment = _call_openai_comment(
                region=region,
                topic_title=title,
                article_url=final_url,
                outlet=outlet,
                evidence=evidence,
                week_mon=week_mon,
                week_sun=week_sun,
                api_key=api_key,
                model=model,
            )
        except (RuntimeError, requests.RequestException, ValueError, TypeError) as e:
            logger.warning("comment LLM failed for %r: %s", title[:60], e)
            continue
        if is_strong_article_comment(comment, region=region):
            return comment
        logger.info("comment rejected (weak form) for %r", title[:60])
    return None


def enrich_public_topics_with_article_comments(
    topics: Sequence[Dict[str, Any]],
    *,
    region: str,
    week_mon: date,
    week_sun: date,
    limit: int = 3,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    search_fn: Callable[..., List[Dict[str, str]]] = search_google_news,
    fetch_fn: Callable[..., Tuple[str, str]] = fetch_page_evidence,
    require_comment: bool = True,
) -> List[Dict[str, Any]]:
    """候補から記事コメントを付け、最大 limit 件返す。

    ``require_comment=True``（既定）: コメントできない題は落とす。
    ``require_comment=False``: 候補順を保ったまま最大 limit 件残し、付く題だけコメントを載せる。
    """
    key = (api_key or openai_api_key()).strip()
    if not key:
        logger.warning("article comments skipped: no OPENAI_API_KEY")
        if require_comment:
            return []
        return [dict(t) for t in list(topics)[: max(0, limit)]]
    mdl = (model or os.getenv("OPENAI_SUMMARY_MODEL") or "gpt-4o-mini").strip()
    selected: List[Dict[str, Any]] = []
    for topic in topics:
        if len(selected) >= limit:
            break
        existing = str(topic.get("comment") or "").strip()
        if is_strong_article_comment(existing, region=region):
            selected.append(dict(topic))
            continue
        comment = try_comment_for_topic(
            topic,
            region=region,
            week_mon=week_mon,
            week_sun=week_sun,
            api_key=key,
            model=mdl,
            search_fn=search_fn,
            fetch_fn=fetch_fn,
        )
        if not comment:
            logger.info(
                "topic without article comment: %s",
                _topic_label(topic)[:80],
            )
            if require_comment:
                continue
            selected.append(dict(topic))
            continue
        row = dict(topic)
        row["comment"] = comment
        # コメントURLを主リンクに寄せる（観測が弱いとき）
        m = re.search(r"(https?://\S+)", comment)
        if m and observation_url_is_weak(_topic_url(row)):
            row["url"] = m.group(1).rstrip(").,]")
        selected.append(row)
    return selected

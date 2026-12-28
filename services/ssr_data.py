"""
SSR（Server-Side Rendering）用トレンドデータ取得モジュール
ページ初回表示時にHTMLに埋め込むため、キャッシュからデータを取得する
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional
from utils.logger_config import get_logger

logger = get_logger(__name__)

# 全部入りタブでSSRするソース一覧（表示順・APIパラメータ）
SSR_SOURCES = [
    {
        'key': 'nhk',
        'manager_key': 'nhk',
        'fetcher': lambda m: m.get_trends(limit=5, force_refresh=False),
        'cache_params': {'limit': 5},
    },
    {
        'key': 'news',
        'manager_key': 'worldnews',
        'fetcher': lambda m: m.get_trends(country='jp', category='general', force_refresh=False),
        'cache_params': {'country': 'jp', 'category': 'general', 'limit': 5},
    },
    {
        'key': 'wikipedia',
        'manager_key': 'wikipedia',
        'fetcher': lambda m: m.get_trends(lang='ja', limit=5, force_refresh=False),
        'cache_params': {'lang': 'ja', 'limit': 5},
    },
    {
        'key': 'google',
        'manager_key': 'google',
        'fetcher': lambda m: m.get_trends(region='JP', force_refresh=False),
        'cache_params': {'region': 'JP', 'limit': 5},
    },
    {
        'key': 'youtube',
        'manager_key': 'youtube',
        'fetcher': lambda m: m.get_trends(region_code='JP', max_results=5, force_refresh=False),
        'cache_params': {'region_code': 'JP', 'max_results': 5},
    },
]

# US全部入りタブでSSRするソース一覧
SSR_SOURCES_US = [
    {
        'key': 'cnn',
        'manager_key': 'cnn',
        'fetcher': lambda m: m.get_trends(limit=5, force_refresh=False),
        'cache_params': {'limit': 5},
    },
    {
        'key': 'worldnews',
        'manager_key': 'worldnews',
        'fetcher': lambda m: m.get_trends(country='us', category=None, page_size=5, force_refresh=False),
        'cache_params': {'country': 'us', 'category': None, 'page_size': 5},
    },
    {
        'key': 'wikipedia',
        'manager_key': 'wikipedia',
        'fetcher': lambda m: m.get_trends(lang='en', limit=5, force_refresh=False),
        'cache_params': {'lang': 'en', 'limit': 5},
    },
    {
        'key': 'google',
        'manager_key': 'google',
        'fetcher': lambda m: m.get_trends(region='US', force_refresh=False),
        'cache_params': {'region': 'US', 'limit': 5},
    },
    {
        'key': 'youtube',
        'manager_key': 'youtube',
        'fetcher': lambda m: m.get_trends(region_code='US', max_results=5, force_refresh=False),
        'cache_params': {'region_code': 'US', 'max_results': 5},
    },
]


def _fetch_one(managers: dict, config: dict) -> tuple:
    """1ソースのデータを取得（キャッシュ優先。manager 無し時は TrendsCache 直読み）"""
    from services.cache_serving import cached_trends_result, resolve_manager_for_request

    key = config['key']
    manager_key = config['manager_key']
    fetcher = config['fetcher']
    manager = resolve_manager_for_request(manager_key, managers or {})
    try:
        # CacheOnlyManagerProxy は get_trends シグネチャがルート用なので SSR は reader を直接使う方が安全
        from services.cache_serving import CacheOnlyManagerProxy
        if isinstance(manager, CacheOnlyManagerProxy):
            ssr_params = config.get('cache_params') or {}
            result = cached_trends_result(manager_key, **ssr_params)
        else:
            result = fetcher(manager)
        if isinstance(result, dict) and result.get('success', True) and result.get('data'):
            return key, result
        if isinstance(result, list) and len(result) > 0:
            return key, {'success': True, 'data': result[:5]}
    except Exception as e:
        logger.debug(f"SSR fetch {key} failed: {e}")
    return key, None


_RANK_NAME_MAX = 42


def _rank_name(item: dict) -> str:
    """1位表示用。引用符と改行を除き、長い見出しは切る。"""
    if not isinstance(item, dict):
        return ""
    raw = item.get("keyword") or item.get("term") or item.get("title") or ""
    text = " ".join(str(raw).split())
    for ch in ("「", "」", '"', "'", "<", ">"):
        text = text.replace(ch, "")
    text = text.strip()
    if len(text) > _RANK_NAME_MAX:
        text = text[: _RANK_NAME_MAX - 1].rstrip() + "…"
    return text


def _first_rank_name(items) -> str:
    if not items:
        return ""
    return _rank_name(items[0])


def _clip_description(sentence: str, limit: int = 155) -> str:
    sentence = " ".join(sentence.split())
    if len(sentence) <= limit:
        return sentence
    return sentence[: limit - 1].rstrip() + "…"


def _compose_description(prefix: str, sentence: str, limit: int = 155) -> str:
    """SERP 用 description。独自価値を先に出し、1位見出しが途中切れするなら付けない。"""
    prefix = " ".join((prefix or "").split())
    sentence = " ".join((sentence or "").split())
    if prefix and sentence:
        combined = f"{prefix} {sentence}"
    else:
        combined = prefix or sentence
    if len(combined) <= limit:
        return combined
    if prefix and len(prefix) <= limit:
        return prefix
    return _clip_description(prefix or sentence, limit)


def build_now_ranking(ssr: Optional[Dict[str, List[dict]]], *, variant: str, now=None) -> Dict[str, str]:
    """いまの1位を1文にする。検索結果・画面先頭・llms.txt で同じ文を使う。

    ニュース / YouTube / Googleトレンド（USは CNN をニュース扱い）の先頭1件。
    時刻は直近の定時版（1・7・13・19時 JST）。
    """
    from services.dashboard.edition_strip import resolve_current_edition

    slot_start, _business_day, _slot = resolve_current_edition(now)
    ssr = ssr or {}
    if variant == "us":
        news_name = _first_rank_name(ssr.get("cnn")) or _first_rank_name(ssr.get("worldnews"))
        bits = [
            ("news", news_name),
            ("YouTube", _first_rank_name(ssr.get("youtube"))),
            ("Google Trends", _first_rank_name(ssr.get("google"))),
        ]
        present = [f'{label} #1 is "{name}"' for label, name in bits if name]
        when = f"{slot_start.strftime('%b')} {slot_start.day}, {slot_start.hour}:00 JST"
        if present:
            sentence = f"{when}. Current U.S. trends: " + ", ".join(present) + "."
        else:
            sentence = (
                f"{when}. Current U.S. trend ranks for news, YouTube, and Google Trends "
                "are listed below."
            )
        # SERP: GSC の us trends today / real-time trends 系クエリ向け
        us_title = "US trends today — Google, YouTube and news in one screen"
        us_desc_prefix = (
            "US trends today. Compare search, YouTube, news and more in one place. "
            "Updated 4 times daily."
        )
        return {
            "sentence": sentence,
            "description": _compose_description(us_desc_prefix, sentence),
            "title": us_title,
        }

    bits_ja = [
        ("ニュース", _first_rank_name(ssr.get("news"))),
        ("YouTube", _first_rank_name(ssr.get("youtube"))),
        ("Googleトレンド", _first_rank_name(ssr.get("google"))),
    ]
    present_ja = [f"{label}1位は「{name}」" for label, name in bits_ja if name]
    when_ja = f"{slot_start.month}月{slot_start.day}日 {slot_start.hour}時（JST）"
    if present_ja:
        sentence_ja = f"{when_ja}の日本。" + "、".join(present_ja) + "。"
    else:
        sentence_ja = (
            f"{when_ja}の日本のトレンド順位。"
            "ニュース・YouTube・Googleトレンドの1位は、下の一覧です。"
        )
    # SERP: 「トレンドランキング リアルタイム」向け。title は維持し、
    # description で横断比較と更新頻度を先に出す。本文 UI は変えない。
    jp_title = "トレンドランキング リアルタイム｜検索・YouTube・ニュース"
    jp_desc_prefix = (
        "トレンドランキング リアルタイム。"
        "複数サービスのトレンドを1か所で比較。1日4回更新。"
    )
    return {
        "sentence": sentence_ja,
        "description": _compose_description(jp_desc_prefix, sentence_ja),
        "title": jp_title,
    }


def _sort_and_limit(key: str, data: list) -> list:
    """ソースごとのソート・件数制限"""
    if not data:
        return []
    limit = 5
    if key == 'google':
        return sorted(data, key=lambda x: (x.get('score') or x.get('popularity') or 0), reverse=True)[:limit]
    if key == 'youtube':
        return sorted(data, key=lambda x: x.get('view_count') or 0, reverse=True)[:limit]
    return data[:limit]


def fetch_ssr_trends(managers: dict) -> Dict[str, List[dict]]:
    """
    全部入りタブ用のトレンドデータを並列取得（キャッシュのみ、外部APIは呼ばない）
    
    Args:
        managers: app.config['TREND_MANAGERS']（空でも cache_serving で読む）
    
    Returns:
        { 'nhk': [item,...], 'news': [...], ... }
        各リストは最大5件
    """
    out = {}
    managers = managers or {}

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(_fetch_one, managers, cfg): cfg for cfg in SSR_SOURCES}
        for future in as_completed(futures):
            try:
                key, result = future.result()
                if result and result.get('data'):
                    data = result['data'] if isinstance(result['data'], list) else []
                    out[key] = _sort_and_limit(key, data)
            except Exception as e:
                logger.debug(f"SSR future error: {e}")
    
    return out


def build_ssr_itemlist_json_ld(
    ssr: Optional[Dict[str, List[dict]]], *, variant: str
) -> Optional[Dict[str, Any]]:
    """
    トレンドのサーバースナップショットを schema.org ItemList として返す（本文との二重表示を避けつつ HTML に含める）。
    variant: 'jp' | 'us'
    """
    if not ssr:
        return None
    if variant == "jp":
        specs = [
            ("google", "Google Trends"),
            ("news", "ニュース"),
            ("youtube", "YouTube"),
        ]
        list_name = "主要トレンド（サーバー側スナップショット）"
    elif variant == "us":
        specs = [
            ("google", "Google Trends"),
            ("cnn", "CNN"),
            ("youtube", "YouTube"),
        ]
        list_name = "Trend highlights (server snapshot)"
    else:
        return None

    elements: List[Dict[str, Any]] = []
    position = 1
    max_items = 24
    for key, label in specs:
        for item in ssr.get(key) or []:
            if len(elements) >= max_items:
                break
            text = (item.get("keyword") or item.get("title") or "").strip()
            if not text:
                continue
            name = f"{label}: {text}"
            if len(name) > 500:
                name = name[:497] + "..."
            elements.append(
                {
                    "@type": "ListItem",
                    "position": position,
                    "name": name,
                }
            )
            position += 1
        if len(elements) >= max_items:
            break

    if not elements:
        return None

    return {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": list_name,
        "numberOfItems": len(elements),
        "itemListElement": elements,
    }


def fetch_ssr_trends_us(managers: dict) -> Dict[str, List[dict]]:
    """
    US全部入りタブ用のトレンドデータを並列取得（キャッシュのみ、外部APIは呼ばない）
    
    Args:
        managers: app.config['TREND_MANAGERS']（空でも cache_serving で読む）
    
    Returns:
        { 'cnn': [...], 'worldnews': [...], 'wikipedia': [...], 'google': [...], 'youtube': [...] }
        各リストは最大5件
    """
    out = {}
    managers = managers or {}

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(_fetch_one, managers, cfg): cfg for cfg in SSR_SOURCES_US}
        for future in as_completed(futures):
            try:
                key, result = future.result()
                if result and result.get('data'):
                    data = result['data'] if isinstance(result['data'], list) else []
                    out[key] = _sort_and_limit(key, data)
            except Exception as e:
                logger.debug(f"SSR US future error: {e}")
    
    return out

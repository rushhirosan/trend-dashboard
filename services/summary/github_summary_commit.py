"""Fly 上で生成した週次 Markdown を GitHub の main に載せる。

note / Substack の貼り付け用ファイルをリポジトリに残すため。
トークンが無い・権限不足のときは False を返し、呼び出し側が警告する。
"""

from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Optional, Sequence

import requests

from utils.logger_config import get_logger

logger = get_logger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
API = "https://api.github.com"


def github_token() -> str:
    return (
        os.getenv("SUMMARY_GITHUB_TOKEN")
        or os.getenv("GITHUB_ACCESS_TOKEN")
        or ""
    ).strip()


def github_repo() -> str:
    return (os.getenv("SUMMARY_GITHUB_REPO") or "rushhirosan/trend-dashboard").strip()


def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "trend-dashboard-weekly-summary",
    }


def _get_file_sha(repo: str, path: str, token: str, branch: str) -> Optional[str]:
    url = f"{API}/repos/{repo}/contents/{path}"
    r = requests.get(
        url,
        headers=_headers(token),
        params={"ref": branch},
        timeout=30,
    )
    if r.status_code == 404:
        return None
    if not r.ok:
        raise RuntimeError(f"GitHub get {path}: HTTP {r.status_code} {r.text[:400]}")
    return str((r.json() or {}).get("sha") or "") or None


def commit_files(
    relative_paths: Sequence[str],
    *,
    message: str,
    branch: str = "main",
) -> bool:
    """相対パスのファイルを Contents API で1ファイルずつ commit（件数は週次4本程度）。"""
    token = github_token()
    if not token:
        logger.warning("github summary commit skipped: no SUMMARY_GITHUB_TOKEN/GITHUB_ACCESS_TOKEN")
        return False
    repo = github_repo()
    ok_any = False
    for rel in relative_paths:
        path = REPO_ROOT / rel
        if not path.is_file():
            logger.warning("github commit skip missing file: %s", rel)
            continue
        body_text = path.read_text(encoding="utf-8")
        content_b64 = base64.b64encode(body_text.encode("utf-8")).decode("ascii")
        sha = _get_file_sha(repo, rel, token, branch)
        payload = {
            "message": message if not ok_any else f"{message} ({rel})",
            "content": content_b64,
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        url = f"{API}/repos/{repo}/contents/{rel}"
        r = requests.put(url, headers=_headers(token), json=payload, timeout=60)
        if not r.ok:
            logger.error(
                "github commit failed %s: HTTP %s %s",
                rel,
                r.status_code,
                r.text[:500],
            )
            return False
        ok_any = True
        logger.info("github committed %s", rel)
    return ok_any


def commit_weekly_summary_files(iso_week: str, *, message: Optional[str] = None) -> bool:
    """jp/us ブリーフと note/substack / x_post を main に載せる。"""
    stem = (iso_week or "").strip()
    if not stem:
        return False
    paths = [
        f"docs/summaries/weekly/{stem}.md",
        f"docs/summaries/weekly/us/{stem}.md",
        f"docs/summaries/weekly/note/{stem}.md",
        f"docs/summaries/weekly/substack/{stem}.md",
        f"docs/summaries/weekly/x_post/{stem}.md",
    ]
    existing = [p for p in paths if (REPO_ROOT / p).is_file()]
    if not existing:
        logger.warning("github weekly commit: no files for %s", stem)
        return False
    msg = message or f"docs(summaries): weekly summary with article comments ({stem})"
    return commit_files(existing, message=msg)

"""Fly APScheduler 用の週次ブリーフ＋ note/Substack 生成ジョブ。

順序: 既刊スキップ判定 → jp/us 生成（記事コメント付き）→ DB upsert →
X 投稿案（note/Substack 由来）→ GitHub に md を載せる → メール。
GHA schedule の代替。手動救済は ai-weekly-summary.yml の workflow_dispatch。
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Sequence

from utils.logger_config import get_logger

logger = get_logger(__name__)

JST = timezone(timedelta(hours=9))
REPO_ROOT = Path(__file__).resolve().parents[2]
REGIONS = ("jp", "us")


@dataclass
class WeeklySummaryJobResult:
    iso_week: str
    week_mon: str
    skipped: bool = False
    reason: str = ""
    generated: list[str] = field(default_factory=list)
    published: list[str] = field(default_factory=list)
    public_posts: list[str] = field(default_factory=list)
    github_ok: bool = False
    email_ok: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        if self.skipped:
            return True
        if self.errors:
            return False
        return bool(self.published) and set(self.published) >= set(REGIONS)


def weekly_summary_on_fly_enabled() -> bool:
    flag = (os.getenv("WEEKLY_SUMMARY_ON_FLY") or "true").strip().lower()
    return flag not in ("0", "false", "no", "off")


def default_week_mon_jst(*, now: Optional[datetime] = None) -> date:
    if now is None:
        now = datetime.now(JST)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=JST)
    else:
        now = now.astimezone(JST)
    today = now.date()
    this_mon = today - timedelta(days=today.isoweekday() - 1)
    return this_mon - timedelta(days=7)


def iso_week_stem(d: date) -> str:
    iso_y, iso_w, _ = d.isocalendar()
    return f"{iso_y}-W{iso_w:02d}"


def _brief_path(region: str, stem: str) -> Path:
    weekly = REPO_ROOT / "docs" / "summaries" / "weekly"
    if region == "us":
        return weekly / "us" / f"{stem}.md"
    return weekly / f"{stem}.md"


def _public_path(region: str, stem: str) -> Path:
    weekly = REPO_ROOT / "docs" / "summaries" / "weekly"
    folder = "substack" if region == "us" else "note"
    return weekly / folder / f"{stem}.md"


def already_published(stem: str) -> bool:
    from services.summary.summary_store import has_document

    return all(has_document("weekly", region, stem) is True for region in REGIONS)


def _run_script(args: Sequence[str], *, timeout: int) -> tuple[int, str]:
    cmd = [sys.executable, *args]
    logger.info("週次ジョブ subprocess: %s", " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        )
    except subprocess.TimeoutExpired as e:
        return 124, f"timeout after {timeout}s: {e}"
    stderr = (proc.stderr or "").strip()
    stdout = (proc.stdout or "").strip()
    detail = "\n".join(x for x in (stdout, stderr) if x)
    return proc.returncode, detail


def generate_region_markdown(week_mon: date, region: str, *, force: bool = True) -> tuple[bool, str]:
    script = str(REPO_ROOT / "scripts" / "generate_ai_weekly_summary.py")
    args = [
        script,
        "--write",
        "--region",
        region,
        "--weekly-for-date",
        week_mon.isoformat(),
    ]
    if force:
        args.append("--force")
    # 記事コメント enrichment は OPENAI_API_KEY + WEEKLY_PUBLIC_ARTICLE_COMMENTS
    timeout = int(os.getenv("WEEKLY_SUMMARY_GENERATE_TIMEOUT_SECONDS", "1200"))
    code, detail = _run_script(args, timeout=timeout)
    if code != 0:
        return False, detail or f"exit {code}"
    path = _brief_path(region, iso_week_stem(week_mon))
    if not path.is_file():
        return False, f"markdown missing after generate: {path}"
    return True, detail


def publish_markdown_to_db(stem: str, regions: Sequence[str] = REGIONS) -> list[str]:
    from services.summary.summary_store import upsert_document

    published: list[str] = []
    for region in regions:
        path = _brief_path(region, stem)
        if not path.is_file():
            logger.warning("週次ジョブ: upsert スキップ（ファイルなし） %s/%s", region, stem)
            continue
        body = path.read_text(encoding="utf-8")
        if upsert_document("weekly", region, stem, body):
            published.append(region)
            logger.info("📝 週次ジョブ upsert OK weekly/%s/%s (%d bytes)", region, stem, len(body))
        else:
            logger.error("❌ 週次ジョブ upsert 失敗 weekly/%s/%s", region, stem)
    return published


def send_emails(stem: str) -> tuple[bool, list[str]]:
    errors: list[str] = []
    try:
        from services.summary.summary_dogfood_email import dogfood_enabled, send_summary_dogfood

        if dogfood_enabled():
            results = send_summary_dogfood(kind="weekly", doc_id=stem, regions=REGIONS)
            failed = [r for r in results if not r.ok and not r.skipped]
            if failed:
                errors.append(
                    "dogfood: "
                    + ", ".join(f"{r.region}:{r.error or 'failed'}" for r in failed)
                )
        else:
            logger.info("週次ジョブ: dogfood スキップ（未設定）")
    except Exception as e:
        logger.exception("週次ジョブ: dogfood 例外")
        errors.append(f"dogfood: {e}")

    try:
        from services.summary.summary_paid_email import send_summary_paid

        results = send_summary_paid(kind="weekly", doc_id=stem)
        failed = [r for r in results if not r.ok and not r.skipped]
        if failed:
            errors.append(
                "paid: "
                + ", ".join(f"{r.email}:{r.error or 'failed'}" for r in failed[:5])
            )
    except Exception as e:
        logger.warning("週次ジョブ: paid メールスキップ/失敗: %s", e)

    return not errors, errors


def run_weekly_summary_job(
    *,
    week_mon: Optional[str] = None,
    force: bool = False,
    send_mail: bool = True,
    commit_github: bool = True,
) -> WeeklySummaryJobResult:
    """本番本線: 生成（記事コメント）→ DB → GitHub → メール。"""
    if week_mon and str(week_mon).strip():
        mon = date.fromisoformat(str(week_mon).strip())
    else:
        mon = default_week_mon_jst()
    stem = iso_week_stem(mon)
    result = WeeklySummaryJobResult(iso_week=stem, week_mon=mon.isoformat())

    if not force and already_published(stem):
        result.skipped = True
        result.reason = "already_published"
        logger.info("✅ 週次ジョブ: 既に DB にあるためスキップ iso_week=%s", stem)
        return result

    for region in REGIONS:
        ok, detail = generate_region_markdown(mon, region, force=True)
        if ok:
            result.generated.append(region)
            pub = _public_path(region, stem)
            if pub.is_file() and pub.stat().st_size > 0:
                result.public_posts.append(region)
        else:
            result.errors.append(f"generate/{region}: {detail[:500]}")
            logger.error("❌ 週次ジョブ generate 失敗 region=%s: %s", region, detail[:500])

    if not result.generated:
        return result

    result.published = publish_markdown_to_db(stem, result.generated)
    for region in result.generated:
        if region not in result.published:
            result.errors.append(f"publish/{region}: upsert_failed")

    missing_public = [r for r in result.generated if r not in result.public_posts]
    if missing_public:
        # 2日ホット0件の週は正常系もありうるが、警告は残す
        logger.warning(
            "⚠️ 週次ジョブ: note/Substack 未生成 region=%s（2日ホット無しの可能性）",
            ",".join(missing_public),
        )

    # note / Substack のあとに X 投稿案（トピック3＋ダッシュボード）
    if result.public_posts:
        try:
            from services.summary.weekly_x_post import write_weekly_x_post

            x_path = write_weekly_x_post(stem, force=True)
            if x_path is not None:
                logger.info("週次ジョブ: X post を更新 %s", x_path)
            else:
                logger.info("週次ジョブ: X post スキップ（トピック無し） iso_week=%s", stem)
        except Exception as e:
            logger.exception("週次ジョブ: X post 生成失敗（継続）")
            logger.warning("⚠️ 週次ジョブ: X post 失敗: %s", e)

    if commit_github and result.published:
        try:
            from services.summary.github_summary_commit import commit_weekly_summary_files

            result.github_ok = commit_weekly_summary_files(stem)
            if not result.github_ok:
                # DB/メールは通っているのでジョブ失敗にはしない（貼り付け用 git は別途救済）
                logger.warning(
                    "⚠️ 週次ジョブ: GitHub への md 反映なし iso_week=%s"
                    "（SUMMARY_GITHUB_TOKEN の contents:write を確認）",
                    stem,
                )
        except Exception as e:
            logger.exception("週次ジョブ: GitHub commit 例外")
            logger.warning("⚠️ 週次ジョブ: GitHub commit 失敗（継続）: %s", e)

    if send_mail and set(result.published) >= set(REGIONS):
        email_ok, email_errors = send_emails(stem)
        result.email_ok = email_ok
        result.errors.extend(email_errors)
    elif send_mail:
        result.errors.append("email_skipped: not_both_regions_published")
        logger.warning(
            "⚠️ 週次ジョブ: 両 region 未揃いのためメールスキップ published=%s",
            result.published,
        )

    if result.ok:
        logger.info(
            "✅ 週次ジョブ完了 iso_week=%s published=%s public=%s github_ok=%s email_ok=%s",
            stem,
            result.published,
            result.public_posts,
            result.github_ok,
            result.email_ok,
        )
    else:
        logger.error(
            "❌ 週次ジョブ失敗 iso_week=%s errors=%s",
            stem,
            result.errors,
        )
    return result

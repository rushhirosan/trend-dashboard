"""weekly_summary_job helpers."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from services.summary.weekly_summary_job import (
    default_week_mon_jst,
    iso_week_stem,
)


def test_default_week_mon_jst_on_monday():
    jst = ZoneInfo("Asia/Tokyo")
    # 2026-11-30 is Monday of W49 → previous week mon is 2026-11-23 (W48)
    now = datetime(2026, 11, 30, 4, 0, tzinfo=jst)
    assert default_week_mon_jst(now=now) == date(2026, 11, 23)
    assert iso_week_stem(date(2026, 11, 23)) == "2026-W48"


def test_iso_week_stem_w49():
    assert iso_week_stem(date(2026, 11, 30)) == "2026-W49"

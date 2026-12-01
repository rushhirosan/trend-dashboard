"""起動時補完（OOM ループ防止）のテスト。"""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytz

from services.scheduler.scheduler_manager import TrendsScheduler


def _make_scheduler(db=None):
    app = MagicMock()
    app.config = {"TREND_MANAGERS": {}}
    sched = TrendsScheduler(app)
    sched.db = db or MagicMock()
    sched._fetching_in_progress = False
    return sched


def test_schedule_startup_skips_when_oom_recovery_recorded():
    db = MagicMock()
    db.count_oom_lock_recoveries.return_value = 2
    db.is_oom_circuit_open.return_value = False
    sched = _make_scheduler(db)
    jst = pytz.timezone("Asia/Tokyo")

    with patch.object(sched, "_retry_slot_by_key") as retry_mock:
        sched._schedule_startup_slot_recovery(["7時"], ["7am_2026-06-20"], jst)
        retry_mock.assert_not_called()


def test_schedule_startup_schedules_gap_retry_not_full_catchup():
    db = MagicMock()
    db.count_oom_lock_recoveries.return_value = 0
    db.has_slot_completed.return_value = False
    sched = _make_scheduler(db)
    jst = pytz.timezone("Asia/Tokyo")

    with patch.object(sched, "_retry_slot_by_key") as retry_mock:
        with patch("services.scheduler.scheduler_manager.threading.Timer") as timer_mock:
            with patch(
                "services.snapshot_slot_health.slot_needs_recovery",
                return_value=True,
            ):
                fixed = jst.localize(__import__("datetime").datetime(2026, 6, 20, 8, 0, 0))
                with patch("services.scheduler.scheduler_manager.datetime") as dt_mock:
                    dt_mock.now.return_value = fixed
                    sched._schedule_startup_slot_recovery(["7時"], ["7am_2026-06-20"], jst)
                timer_mock.assert_called_once()
                callback = timer_mock.call_args[0][1]
                callback()
                retry_mock.assert_called_once_with("7am_2026-06-20")


def test_retry_slot_by_key_marks_gap_retry_only_when_slot_completed():
    db = MagicMock()
    db.has_slot_completed.side_effect = lambda key: key == "7am_2026-06-20"
    db.is_oom_circuit_open.return_value = False
    sched = _make_scheduler(db)

    with patch.object(sched, "_fetch_all_trends", return_value=True):
        with patch(
            "services.snapshot_slot_health.slot_needs_recovery", return_value=True
        ):
            with patch(
                "services.snapshot_slot_health.slot_is_fully_done", return_value=True
            ):
                sched._retry_slot_by_key("7am_2026-06-20")

    db.mark_slot_completed.assert_called_once_with("gap_retry_7am_2026-06-20")


def test_retry_slot_by_key_does_not_mark_gap_retry_when_slot_incomplete():
    db = MagicMock()
    db.has_slot_completed.return_value = False
    db.is_oom_circuit_open.return_value = False
    sched = _make_scheduler(db)

    with patch.object(sched, "_fetch_all_trends", return_value=True):
        with patch(
            "services.snapshot_slot_health.slot_needs_recovery", return_value=True
        ):
            sched._retry_slot_by_key("7am_2026-06-20")

    db.mark_slot_completed.assert_not_called()


def test_schedule_startup_retries_in_window_slot_before_gap_retry():
    """07:12 起動でも 7am 未完了なら T+35 を待たずに delayed gap_retry する。"""
    db = MagicMock()
    db.count_oom_lock_recoveries.return_value = 0
    db.has_slot_completed.return_value = False
    sched = _make_scheduler(db)
    jst = pytz.timezone("Asia/Tokyo")

    with patch.object(sched, "_retry_slot_by_key") as retry_mock:
        with patch("services.scheduler.scheduler_manager.threading.Timer") as timer_mock:
            with patch(
                "services.snapshot_slot_health.slot_needs_recovery",
                return_value=True,
            ):
                fixed = jst.localize(datetime(2026, 6, 20, 7, 12, 0))
                with patch("services.scheduler.scheduler_manager.datetime") as dt_mock:
                    dt_mock.now.return_value = fixed
                    sched._schedule_startup_slot_recovery(
                        ["7時"], ["7am_2026-06-20"], jst
                    )
                timer_mock.assert_called_once()
                callback = timer_mock.call_args[0][1]
                callback()
                retry_mock.assert_called_once_with("7am_2026-06-20")


def test_try_acquire_retries_after_stale_recover_for_gap_retry():
    db = MagicMock()
    db.try_acquire_scheduler_lock_db.side_effect = [False, True]
    sched = _make_scheduler(db)

    with patch("services.scheduler.scheduler_manager.USE_DB_LOCK", True):
        with patch.object(sched, "_try_recover_stale_scheduler_lock", return_value=True):
            handle = sched._try_acquire_scheduler_lock(resume_after_recover=True)

    assert handle is not None
    assert handle[0] == "db"
    assert db.try_acquire_scheduler_lock_db.call_count == 2


def test_try_acquire_does_not_resume_after_stale_recover_by_default():
    db = MagicMock()
    db.try_acquire_scheduler_lock_db.return_value = False
    sched = _make_scheduler(db)

    with patch("services.scheduler.scheduler_manager.USE_DB_LOCK", True):
        with patch.object(sched, "_try_recover_stale_scheduler_lock", return_value=True):
            handle = sched._try_acquire_scheduler_lock()

    assert handle is None
    assert db.try_acquire_scheduler_lock_db.call_count == 1


def test_startup_check_skips_gap_retry_when_db_unknown():
    """DB 不通で has_slot_completed が None のとき、未完了扱いでリトライしない。"""
    db = MagicMock()
    db.has_slot_completed.return_value = None
    db.is_oom_circuit_open.return_value = False
    sched = _make_scheduler(db)
    jst = pytz.timezone("Asia/Tokyo")
    fixed = jst.localize(datetime(2026, 10, 17, 6, 2, 0))

    with patch("services.scheduler.scheduler_manager.datetime") as dt_mock:
        dt_mock.now.return_value = fixed
        with patch.object(sched, "_schedule_startup_slot_recovery") as schedule_mock:
            sched._check_and_execute_missed_job(jst)

    schedule_mock.assert_not_called()


def test_try_acquire_db_unavailable_does_not_look_like_lock_held():
    db = MagicMock()
    db.try_acquire_scheduler_lock_db.return_value = None
    sched = _make_scheduler(db)

    with patch("services.scheduler.scheduler_manager.USE_DB_LOCK", True):
        handle = sched._try_acquire_scheduler_lock(resume_after_recover=True)

    assert handle == ("unavailable", None)
    db.try_acquire_scheduler_lock_db.assert_called_once()


def test_recover_stale_lock_on_startup_when_holder_dead():
    db = MagicMock()
    db.get_scheduler_lock_status.return_value = {"holder_id": "host-999999-1"}
    sched = _make_scheduler(db)

    with patch("services.scheduler.scheduler_manager.USE_DB_LOCK", True):
        with patch(
            "services.scheduler.scheduler_manager.is_local_holder_process_dead",
            return_value=True,
        ):
            with patch.object(sched, "_try_recover_stale_scheduler_lock") as recover_mock:
                sched._recover_stale_lock_on_startup()
                recover_mock.assert_called_once()


def test_schedule_deferred_gap_retry_once_per_slot():
    sched = _make_scheduler()
    with patch("services.scheduler.scheduler_manager.threading.Timer") as timer_mock:
        assert sched._schedule_deferred_gap_retry("7pm_2026-11-30") is True
        assert sched._schedule_deferred_gap_retry("7pm_2026-11-30") is False
        timer_mock.assert_called_once()
        delay = timer_mock.call_args[0][0]
        assert delay == 600
        callback = timer_mock.call_args[0][1]
        with patch.object(sched, "_retry_slot_by_key") as retry_mock:
            callback()
            retry_mock.assert_called_once_with("7pm_2026-11-30")


def test_gap_retry_lock_skip_schedules_deferred_retry():
    """gap_retry がロック競合で落ちたら遅延再試行を1回予約する。"""
    sched = _make_scheduler()
    sched.alert_service = MagicMock()
    sent = []
    sched._send_alert = lambda *a, **k: sent.append(a)

    with patch.object(sched, "_is_oom_fetch_blocked", return_value=False):
        with patch.object(sched, "_is_recent_deploy", return_value=False):
            with patch.object(sched, "_try_acquire_scheduler_lock", return_value=None):
                with patch.object(
                    sched, "_schedule_deferred_gap_retry", return_value=True
                ) as defer_mock:
                    with patch.object(sched, "_gap_retry_lock_delay_seconds", return_value=600):
                        ran = sched._fetch_all_trends(
                            force=True,
                            trigger_source="gap_retry",
                            slot_key_override="7pm_2026-11-30",
                        )

    assert ran is False
    defer_mock.assert_called_once_with("7pm_2026-11-30")
    assert sent
    assert "再試行" in sent[0][2]


def test_notify_worker_shutdown_interrupted_sends_discord():
    sched = _make_scheduler()
    sent = []
    sched._send_alert = lambda *a, **k: sent.append((a, k))

    sched._notify_worker_shutdown_interrupted(
        slot_key="7pm_2026-11-30",
        trigger_source="scheduler",
        execution_id="scheduler_test",
    )

    assert len(sent) == 1
    args, _kwargs = sent[0]
    assert args[0] == "warning"
    assert "中断" in args[1]
    assert args[3]["スロット"] == "7pm_2026-11-30"

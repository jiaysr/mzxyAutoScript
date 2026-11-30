# -*- coding: utf-8 -*-
"""世界任务排期：默认 09:00 走正常间隔，其它时间强制第二天设定值。"""
from datetime import datetime, time, timedelta

import pytest

from tasks.WorldTask.schedule import (next_run_at_server_update,
                                      next_world_task_run,
                                      run_at_server_update)


@pytest.mark.parametrize('server_update, expected', [
    (time(0, 0), time(9, 0)),
    (time(8, 59, 59), time(9, 0)),
    (time(9, 0, 1), time(9, 0, 1)),    # 只有 09:00:00 是默认哨兵
    (time(12, 34, 56), time(12, 34, 56)),
    (time(23, 59, 59), time(23, 59, 59)),
])
def test_non_default_server_update_forces_tomorrow_or_clamps_to_nine(server_update, expected):
    now = datetime(2026, 11, 30, 14, 20)
    result = next_run_at_server_update(now, server_update)

    assert result == datetime(2026, 12, 1, expected.hour, expected.minute, expected.second)


def test_default_nine_uses_normal_interval_instead_of_forcing_nine():
    now = datetime(2026, 11, 30, 14, 20)
    result = next_world_task_run(now, time(9, 0), timedelta(days=1))

    # 默认 09:00 不强制改成 09:00，而是保持正常间隔得到的 14:20。
    assert result == datetime(2026, 12, 1, 14, 20)


def test_default_nine_still_clamps_normal_interval_into_open_window():
    now = datetime(2026, 12, 1, 0, 20)
    result = next_world_task_run(now, time(9, 0), timedelta(days=1))
    assert result == datetime(2026, 12, 2, 9, 0)


def test_next_run_respects_delay_date():
    now = datetime(2026, 11, 30, 14, 20)
    result = next_run_at_server_update(now, time(12, 0), delay_date=2)
    assert result == datetime(2026, 12, 2, 12, 0)


def test_early_manual_run_uses_todays_configured_time():
    now = datetime(2026, 11, 30, 8, 0)
    assert run_at_server_update(now, time(12, 0)) == datetime(2026, 11, 30, 12, 0)
    assert run_at_server_update(now, time(8, 30)) == datetime(2026, 11, 30, 9, 0)


def test_float_time_only_applies_when_clamped_to_nine(monkeypatch):
    monkeypatch.setattr('tasks.WorldTask.schedule.random.randint', lambda _a, _b: 120)
    now = datetime(2026, 11, 30, 14, 20)

    assert next_run_at_server_update(now, time(8, 0), float_seconds=300) == (
        datetime(2026, 12, 1, 9, 2)
    )
    # 有效配置直接使用设定值，不额外加随机延迟。
    assert next_run_at_server_update(now, time(12, 0), float_seconds=300) == (
        datetime(2026, 12, 1, 12, 0)
    )

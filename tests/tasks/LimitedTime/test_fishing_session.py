# -*- coding: utf-8 -*-
"""限时活动-钓鱼 时段计算测试（不连设备）"""
from datetime import datetime
from types import SimpleNamespace

from tasks.LimitedTime.Fishing.session import (SESSIONS, active_session,
                                                next_session_start,
                                                selected_sessions,
                                                session_bounds)


def _config(join_13_15: bool = True, join_22_15: bool = True):
    return SimpleNamespace(join_13_15=join_13_15, join_22_15=join_22_15)


def test_sessions_and_selection():
    assert [session.name for session in SESSIONS] == ['13:15-13:35', '22:15-22:35']
    assert [s.name for s in selected_sessions(_config())] == ['13:15-13:35', '22:15-22:35']
    assert [s.name for s in selected_sessions(_config(False, True))] == ['22:15-22:35']
    assert selected_sessions(_config(False, False)) == []


def test_session_bounds():
    start, end = session_bounds(SESSIONS[0], datetime(2026, 12, 8).date())
    assert start == datetime(2026, 12, 8, 13, 15)
    assert end == datetime(2026, 12, 8, 13, 35)


def test_active_session_boundaries():
    config = _config()
    assert active_session(config, datetime(2026, 12, 8, 13, 14, 59)) is None
    assert active_session(config, datetime(2026, 12, 8, 13, 15)) == SESSIONS[0]
    assert active_session(config, datetime(2026, 12, 8, 13, 34, 59)) == SESSIONS[0]
    assert active_session(config, datetime(2026, 12, 8, 13, 35)) is None
    assert active_session(config, datetime(2026, 12, 8, 22, 20)) == SESSIONS[1]


def test_active_session_respects_selection():
    config = _config(join_13_15=False, join_22_15=True)
    assert active_session(config, datetime(2026, 12, 8, 13, 20)) is None
    assert active_session(config, datetime(2026, 12, 8, 22, 20)) == SESSIONS[1]


def test_next_session_start_today_and_tomorrow():
    config = _config()
    # 凌晨：下一场是今天 13:15
    assert next_session_start(config, datetime(2026, 12, 8, 9, 0)) == datetime(2026, 12, 8, 13, 15)
    # 下午：下一场是今天 22:15
    assert next_session_start(config, datetime(2026, 12, 8, 14, 0)) == datetime(2026, 12, 8, 22, 15)
    # 两场都结束后：明天 13:15
    assert next_session_start(config, datetime(2026, 12, 8, 23, 0)) == datetime(2026, 12, 9, 13, 15)
    # 只参加晚场：今天晚场之后是明天晚场
    assert next_session_start(_config(False, True), datetime(2026, 12, 8, 14, 0)) == datetime(2026, 12, 8, 22, 15)
    assert next_session_start(_config(False, True), datetime(2026, 12, 8, 23, 0)) == datetime(2026, 12, 9, 22, 15)


def test_next_session_start_none_without_selection():
    assert next_session_start(_config(False, False), datetime(2026, 12, 8, 23, 0)) is None

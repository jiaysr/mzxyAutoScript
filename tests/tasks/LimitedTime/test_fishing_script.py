# -*- coding: utf-8 -*-
"""限时活动-钓鱼 流程辅助测试（不连设备）"""
from datetime import datetime
from types import SimpleNamespace

import pytest

from module.exception import TaskEnd
from tasks.LimitedTime.Fishing.script_task import (FishingNotOpen,
                                                    FishingResume,
                                                    ScriptTask)


def _config(join_13_15: bool = True, join_22_15: bool = True):
    inner = SimpleNamespace(join_13_15=join_13_15, join_22_15=join_22_15)
    return SimpleNamespace(fishing=SimpleNamespace(fishing_config=inner))


def test_outside_session_returns_without_entering():
    task = object.__new__(ScriptTask)
    task.config = _config(join_13_15=False, join_22_15=False)
    task._session = None
    task._session_end = None
    task.ensure_in_activity_map = lambda: (_ for _ in ()).throw(
        AssertionError('should not enter outside session'))

    ScriptTask.fishing_flow(task)

    assert task._session is None


def test_death_resume_raises_resume_signal():
    task = object.__new__(ScriptTask)
    with pytest.raises(FishingResume) as exc:
        ScriptTask.handle_death_resume(task)
    assert exc.value.reason == 'death'


def test_position_uses_configured_coord():
    task = object.__new__(ScriptTask)
    inner = SimpleNamespace(fishing_coord='150,180')
    task.config = SimpleNamespace(fishing=SimpleNamespace(fishing_config=inner))
    task.FISHING_MAP = '钓鱼广场'
    task.FISHING_POSITION_TOLERANCE = 3
    task.map_move_read_pos = lambda: ('钓鱼广场', 150, 180)
    task.map_name_match = lambda a, b: a == b

    assert ScriptTask.ensure_fishing_position(task) is True


def test_enter_fishing_map_raises_when_game_reports_closed():
    task = object.__new__(ScriptTask)
    task.ENTER_TIMEOUT = 5
    task.FISHING_MAP = '钓鱼广场'
    task.I_FISHING_ENTER = SimpleNamespace(name='fishing_enter', coord=lambda: (0, 0))
    task.O_DIALOG_TEXT = object()
    task.open_limited_time_page = lambda: None
    task.ui_limited_time_tab_click = lambda *args, **kwargs: True
    task.wait_until_appear = lambda *args, **kwargs: True
    task.screenshot = lambda: None
    task.map_in_location = lambda name: False
    task.dialog_appear = lambda rule, text: True

    with pytest.raises(FishingNotOpen):
        ScriptTask.enter_fishing_map(task)


def test_disconnect_resume_raises_resume_signal():
    task = object.__new__(ScriptTask)
    with pytest.raises(FishingResume) as exc:
        ScriptTask.handle_disconnect_resume(task)
    assert exc.value.reason == 'disconnect'


def test_run_schedules_next_session_target():
    class FakeTask:
        config = _config()

        def fishing_flow(self):
            self.flowed = True

        def next_run_target(self, success):
            self.success = success
            return datetime(2026, 12, 9, 13, 15)

        def set_next_run(self, **kwargs):
            self.scheduled = kwargs

    task = FakeTask()
    with pytest.raises(TaskEnd):
        ScriptTask.run(task)

    assert task.flowed is True
    assert task.success is True
    assert task.scheduled == {
        'task': 'Fishing',
        'target': datetime(2026, 12, 9, 13, 15),
        'success': None,
        'finish': True,
        'server': False,
    }


def test_run_without_next_session_uses_daily_interval():
    class FakeTask:
        config = _config()

        def fishing_flow(self):
            pass

        def next_run_target(self, success):
            return None

        def set_next_run(self, **kwargs):
            self.scheduled = kwargs

    task = FakeTask()
    with pytest.raises(TaskEnd):
        ScriptTask.run(task)

    assert task.scheduled == {'task': 'Fishing', 'success': True, 'finish': True}


def test_run_failure_keeps_failure_flag():
    class FakeTask:
        config = _config()

        def fishing_flow(self):
            raise RuntimeError('boom')

        def next_run_target(self, success):
            self.success = success
            return None

        def set_next_run(self, **kwargs):
            self.scheduled = kwargs

    task = FakeTask()
    with pytest.raises(RuntimeError):
        ScriptTask.run(task)

    assert task.success is False
    assert task.scheduled == {'task': 'Fishing', 'success': False, 'finish': True}


def test_run_handles_not_open_as_failure():
    class FakeTask:
        config = _config()

        def fishing_flow(self):
            raise FishingNotOpen('当前不是钓鱼活动开启时间')

        def next_run_target(self, success):
            self.success = success
            return None

        def set_next_run(self, **kwargs):
            self.scheduled = kwargs

    task = FakeTask()
    with pytest.raises(TaskEnd):
        ScriptTask.run(task)

    assert task.success is False
    assert task.scheduled == {'task': 'Fishing', 'success': False, 'finish': True}

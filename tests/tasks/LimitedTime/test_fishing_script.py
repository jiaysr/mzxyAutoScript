# -*- coding: utf-8 -*-
"""限时活动-钓鱼 流程辅助测试（不连设备）"""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from module.exception import GameStuckError, TaskEnd
from tasks.LimitedTime.Fishing import script_task as fishing_script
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


def test_position_reenters_map_then_walks_to_target():
    # 人物已经离开活动地图时：先重新进图，再从入口走回配置的钓鱼点，
    # 不能把「已经进图」直接当成「已经站在钓鱼点」
    task = object.__new__(ScriptTask)
    inner = SimpleNamespace(fishing_coord='150,180')
    task.config = SimpleNamespace(fishing=SimpleNamespace(fishing_config=inner))
    task.FISHING_MAP = '钓鱼广场'
    task.FISHING_POSITION_TOLERANCE = 3
    positions = [('建木城外', 100, 100), ('钓鱼广场', 10, 10)]
    task.map_move_read_pos = lambda: positions.pop(0)
    task.map_name_match = lambda a, b: a == b
    entered = []
    task.ensure_in_activity_map = lambda: entered.append(True) or True
    moved = []
    task.map_go_to_coordinate = lambda x, y, **kwargs: moved.append((x, y))

    assert ScriptTask.ensure_fishing_position(task) is True
    assert entered == [True]
    assert moved == [(150, 180)]


def test_restore_position_retries_then_raises():
    task = object.__new__(ScriptTask)
    task.POSITION_RETRY = 3
    task.device = SimpleNamespace(sleep=lambda seconds: None)
    task.ensure_fishing_position = lambda: False

    with pytest.raises(GameStuckError):
        ScriptTask.restore_fishing_position(task, datetime.now() + timedelta(seconds=30))


def test_restore_position_stops_when_session_ended():
    task = object.__new__(ScriptTask)
    task.POSITION_RETRY = 3
    task.ensure_fishing_position = lambda: (_ for _ in ()).throw(
        AssertionError('should not check position after session ended'))

    assert ScriptTask.restore_fishing_position(
        task, datetime.now() - timedelta(seconds=1)) is False


def test_fishing_loop_restores_position_before_clicking():
    task = object.__new__(ScriptTask)
    task.POSITION_CHECK_INTERVAL = 0
    calls = []
    task.restore_fishing_position = lambda end: calls.append('restore') or True

    def click():
        calls.append('click')
        raise StopIteration

    task.click_fishing_button = click

    with pytest.raises(StopIteration):
        ScriptTask.fishing_loop(task, datetime.now() + timedelta(seconds=5))

    assert calls[0] == 'restore'
    assert calls[-1] == 'click'


def test_fishing_loop_does_not_click_when_position_unconfirmed():
    task = object.__new__(ScriptTask)
    task.restore_fishing_position = lambda end: False
    task.click_fishing_button = lambda: (_ for _ in ()).throw(
        AssertionError('should not click before returning to fishing point'))

    ScriptTask.fishing_loop(task, datetime.now() + timedelta(seconds=5))


def test_enter_fishing_map_raises_when_game_reports_closed():
    task = object.__new__(ScriptTask)
    task.ENTER_TIMEOUT = 5
    task.FISHING_MAP = '钓鱼广场'
    task.ui_current = 'stale_page'
    task.ui_reset_current_page = lambda: setattr(task, 'ui_current', None)
    task.ui_goto = lambda page, timeout=60: True
    task.I_FISHING_ENTER = SimpleNamespace(name='fishing_enter', coord=lambda: (0, 0))
    task.O_DIALOG_TEXT = object()
    task.screenshot = lambda: None
    task.map_in_location = lambda name: False
    task.dialog_appear = lambda rule, text: True

    with pytest.raises(FishingNotOpen):
        ScriptTask.enter_fishing_map(task)

    # 进图前会清掉旧的页面缓存，强制重新识别当前页面
    assert task.ui_current is None


def test_enter_fishing_map_raises_when_page_not_reachable():
    task = object.__new__(ScriptTask)
    task.ENTER_TIMEOUT = 5
    task.ui_current = None
    task.ui_reset_current_page = lambda: None
    task.ui_goto = lambda page, timeout=60: False

    with pytest.raises(GameStuckError):
        ScriptTask.enter_fishing_map(task)


def test_click_fishing_button_resets_click_record(monkeypatch):
    monkeypatch.setattr(fishing_script, 'fishing_button_state',
                        lambda image, roi=None: (True, True, 200.0))
    cleared = []
    task = object.__new__(ScriptTask)
    task.FISHING_BUTTON_ROI = (0, 0, 1, 1)
    task.CLICK_INTERVAL = 0
    task._last_button_state = None
    task._click_count = 0
    task.C_FISHING_BUTTON = SimpleNamespace(name='fishing_button', coord=lambda: (5, 5))
    task.device = SimpleNamespace(image=None,
                                  click=lambda **kwargs: None,
                                  sleep=lambda seconds: None,
                                  click_record_clear=lambda: cleared.append(True))
    task.screenshot = lambda: None

    ScriptTask.click_fishing_button(task)

    assert task._click_count == 1
    assert cleared == [True]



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

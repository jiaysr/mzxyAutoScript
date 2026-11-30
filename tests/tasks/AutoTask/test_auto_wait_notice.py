# -*- coding: utf-8 -*-
"""自动任务等待阶段的提示横幅处理测试（不连设备）

真机 `auto_no_running` 现场里反复出现三种横幅：
- 自动任务已中断，可再次点击全部自动继续执行
- 战斗中无法使用传送阵（会压在复活弹窗上面）
- 手慢了一步，被别人抢先了！
它们都盖在主页面的「自动任务中」文字上，不关掉会被误判成自动任务没在跑，
最后白白等到 unknown 上限再重启游戏。这里锁住：
1. 三种横幅都能识别，自动任务已中断返回 interrupted；
2. 关横幅会点右上角绿X；
3. 自动任务已中断关掉后先复查「任务已全部完成」，没完成才返回 interrupted；
4. wait_auto_finish 收到 interrupted 立即返回，不再空等；
5. handle_death 先关横幅再复活。
"""
from types import SimpleNamespace

import pytest

from tasks.AutoTask.script_task import ScriptTask


class FakeOcrItem:
    def __init__(self, text):
        self.ocr_text = text


class FakeOcrRule:
    def __init__(self, texts):
        self.texts = texts
        self.calls = 0

    def detect_and_ocr(self, image, logDisplay=False):
        self.calls += 1
        return [FakeOcrItem(text) for text in self.texts]


class FakeNoticeTask(ScriptTask):
    def __init__(self, texts=()):
        self.device = SimpleNamespace(
            image=object(),
            sleep=lambda seconds: None,
            click_record_clear=lambda: None,
        )
        self.O_AUTO_WAIT_NOTICE = FakeOcrRule(list(texts))


# ---------------------------------------------------------------- 识别 / 关闭横幅
@pytest.mark.parametrize('text, expected', [
    ('自动任务已中断，可再次点击全部自动继续执行', 'interrupted'),
    ('战斗中无法使用传送阵', 'notice'),
    ('手慢了一步，被别人抢先了！', 'notice'),
    ('任务已全部完成', ''),
    ('自动任务中', ''),
])
def test_read_wait_notice(text, expected):
    assert FakeNoticeTask([text]).read_wait_notice() == expected


def test_read_wait_notice_joins_wrapped_lines():
    task = FakeNoticeTask(['自动任务已中断，可再次点击全部自动继续执', '行'])
    assert task.read_wait_notice() == 'interrupted'


class CloseTask(FakeNoticeTask):
    def __init__(self, x_appear=True, kind='interrupted'):
        super().__init__()
        self.x_appear = x_appear
        self.kind = kind
        self.clicked = 0

    def appear(self, target, interval=None, threshold=None):
        return self.x_appear

    def read_wait_notice(self):
        return self.kind

    def appear_then_click(self, target, **kwargs):
        self.clicked += 1
        return True


def test_close_wait_notice_clicks_green_x():
    task = CloseTask()
    assert task.close_wait_notice() == 'interrupted'
    assert task.clicked == 1


def test_close_wait_notice_skips_ocr_without_green_x():
    task = CloseTask(x_appear=False)
    task.O_AUTO_WAIT_NOTICE = FakeOcrRule(['自动任务已中断'])
    assert task.close_wait_notice() == ''
    assert task.clicked == 0
    assert task.O_AUTO_WAIT_NOTICE.calls == 0


def test_close_wait_notice_does_not_click_finish_popup():
    task = CloseTask(kind='')
    assert task.close_wait_notice() == ''
    assert task.clicked == 0


# ---------------------------------------------------------------- wait_auto_finish
class WaitTask(ScriptTask):
    def __init__(self, notices):
        self.notices = list(notices)
        self.screenshots = 0
        self._waiting_auto = False
        self._wait_notice = ''
        self.device = SimpleNamespace(
            sleep=lambda seconds: None,
            click_record_clear=lambda: None,
        )
        self.config = SimpleNamespace(
            auto_task=SimpleNamespace(
                auto_task_config=SimpleNamespace(running_check_interval=0)))
        self._finished = False
        self.finish_found = False
        self.finish_checked = False

    def reset_records(self):
        pass

    def screenshot(self):
        self.screenshots += 1
        if self.notices:
            self._wait_notice = self.notices.pop(0)
        return object()

    def auto_finished(self):
        return self._finished

    def auto_running(self):
        return True

    def appear_then_click(self, target, **kwargs):
        return True

    def finish_after_interrupt(self, timeout=None):
        self.finish_checked = True
        return self.finish_found

    def other_task_due_soon(self):
        return False


def test_wait_auto_finish_returns_interrupted_immediately():
    task = WaitTask(['interrupted'])
    assert task.wait_auto_finish(timeout=30) == 'interrupted'
    assert task.screenshots == 1          # 没有继续空等
    assert task.finish_checked is True    # 关横幅后查过完成弹窗
    assert task._waiting_auto is False    # finally 已复位


def test_wait_auto_finish_interrupted_but_finished_returns_finished():
    task = WaitTask(['interrupted'])
    task.finish_found = True
    assert task.wait_auto_finish(timeout=30) == 'finished'


class InterruptFinishTask(ScriptTask):
    def __init__(self, finished_after):
        self.finished_after = finished_after
        self.checks = 0
        self.closed = 0
        self.device = SimpleNamespace(
            screenshot=lambda: None,
            sleep=lambda seconds: None,
            click_record_clear=lambda: None,
        )

    def auto_finished(self):
        self.checks += 1
        return self.checks >= self.finished_after

    def appear_then_click(self, target, **kwargs):
        self.closed += 1
        return True


def test_finish_after_interrupt_polls_until_finish():
    task = InterruptFinishTask(finished_after=3)
    assert task.finish_after_interrupt(timeout=2) is True
    assert task.checks == 3
    assert task.closed == 1


def test_finish_after_interrupt_returns_false_when_not_finished():
    task = InterruptFinishTask(finished_after=999)
    assert task.finish_after_interrupt(timeout=0) is False
    assert task.checks == 1
    assert task.closed == 0


def test_wait_auto_finish_keeps_waiting_after_notice():
    task = WaitTask(['notice'])
    task._finished = False
    # 第二次截图前把完成弹窗置出来
    original_screenshot = task.screenshot

    def screenshot():
        original_screenshot()
        if task.screenshots >= 2:
            task._finished = True
        return object()

    task.screenshot = screenshot
    assert task.wait_auto_finish(timeout=30) == 'finished'
    assert task.screenshots == 2


def test_wait_auto_finish_notice_resets_unknown_count():
    # 连续出现提示横幅不应累计成「未检测到自动任务中」，否则又会重启游戏
    limit = ScriptTask.AUTO_UNKNOWN_LIMIT
    task = WaitTask(['notice'] * (limit + 1))
    original_screenshot = task.screenshot

    def screenshot():
        original_screenshot()
        if task.screenshots > limit:
            task._finished = True
        return object()

    task.screenshot = screenshot
    assert task.wait_auto_finish(timeout=30) == 'finished'
    assert task.screenshots == limit + 1


# ---------------------------------------------------------------- handle_death 顺序
class DeathTask(ScriptTask):
    def __init__(self, death=True):
        self._waiting_auto = True
        self._wait_notice = ''
        self.death = death
        self.calls = []
        self.device = SimpleNamespace(
            screenshot=lambda: self.calls.append('shot'))

    def close_wait_notice(self):
        self.calls.append('close')
        return 'notice'

    def appear(self, target, interval=None, threshold=None):
        self.calls.append('appear')
        return self.death

    def revive(self):
        self.calls.append('revive')

    def handle_death_resume(self):
        self.calls.append('resume')


def test_handle_death_closes_notice_before_revive():
    task = DeathTask(death=True)
    task.handle_death()
    # 关横幅 -> 刷新画面 -> 判死亡 -> 复活 -> 续跑
    assert task.calls == ['close', 'shot', 'appear', 'revive', 'resume']
    assert task._wait_notice == 'notice'


def test_handle_death_still_closes_notice_without_death():
    task = DeathTask(death=False)
    task.handle_death()
    assert task.calls == ['close', 'shot', 'appear']

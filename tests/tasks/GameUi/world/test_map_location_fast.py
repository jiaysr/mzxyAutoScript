# -*- coding: utf-8 -*-
"""当前位置 OCR 快路径测试（不连设备）"""
from types import SimpleNamespace

from tasks.GameUi.world.map import MapNavigation


class FakeRule:
    roi = tuple(MapNavigation.O_MAP_LOCATION.roi)

    def __init__(self, text, score):
        self.model = SimpleNamespace(ocr_single_line=lambda image: (text, score))

    def crop(self, image, roi):
        return image

    def pre_process(self, crop):
        return crop


class FakeDirect:
    def __init__(self, text=''):
        self.text = text
        self.calls = 0

    def detect_and_ocr(self, image, logDisplay=False):
        self.calls += 1
        if not self.text:
            return []
        return [SimpleNamespace(ocr_text=self.text, score=0.99)]


def make_task(rule, direct=None):
    direct = direct or FakeDirect()
    task = SimpleNamespace(
        device=SimpleNamespace(image=SimpleNamespace(size=1)),
        screenshot=lambda: None,
        O_MAP_LOCATION_COLOR=rule,
        O_MAP_LOCATION=direct,
        MAP_LOCATION_REC_MIN_SCORE=0.8,
        MAP_LOCATION_REC_MAX_LEN=32,
        _last_map_location=None,
        map_parse_location=MapNavigation.map_parse_location,
    )
    task.map_current_location_text_fast = lambda image: MapNavigation.map_current_location_text_fast(task, image)
    return task, direct


def test_fast_path_reads_white_location_without_direct_detection():
    task, direct = make_task(FakeRule('沼泽427,59', 0.99))

    assert MapNavigation.map_current_location(task, image=task.device.image) == ('沼泽', 427, 59)
    assert direct.calls == 0


def test_fast_path_falls_back_when_score_is_low():
    direct = FakeDirect('古碑林70,112')
    task, _ = make_task(FakeRule('古碑林70,112', 0.5), direct)

    assert MapNavigation.map_current_location(task, image=task.device.image) == ('古碑林', 70, 112)
    assert direct.calls == 1


def test_fast_path_falls_back_when_text_cannot_be_parsed():
    direct = FakeDirect('忘川412,375')
    task, _ = make_task(FakeRule('读不出来', 0.99), direct)

    assert MapNavigation.map_current_location(task, image=task.device.image) == ('忘川', 412, 375)
    assert direct.calls == 1


def test_fast_path_takes_one_screenshot_when_image_not_supplied():
    shots = []

    def screenshot():
        shots.append(1)

    task, direct = make_task(FakeRule('沼泽427,59', 0.99))
    task.screenshot = screenshot

    assert MapNavigation.map_current_location(task) == ('沼泽', 427, 59)
    assert shots == [1]
    assert direct.calls == 0

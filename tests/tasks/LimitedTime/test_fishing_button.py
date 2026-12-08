# -*- coding: utf-8 -*-
"""限时活动-钓鱼 按钮状态识别测试（不连设备）"""
import numpy as np

from tasks.LimitedTime.Fishing.button import (FISHING_BUTTON_ROI,
                                               fishing_button_metrics,
                                               fishing_button_state)


def _image_with_button(color):
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    x, y, w, h = FISHING_BUTTON_ROI
    image[y:y + h, x:x + w] = color
    return image


def test_bright_blue_button_is_ready():
    # RGB：蓝色占主导且亮度高
    present, ready, value = fishing_button_state(_image_with_button((20, 120, 230)))
    assert present is True
    assert ready is True
    assert value >= 200


def test_dark_blue_button_is_cooling_down():
    present, ready, value = fishing_button_state(_image_with_button((5, 35, 75)))
    assert present is True
    assert ready is False
    assert value < 130


def test_sand_background_is_not_a_button():
    present, ready, value = fishing_button_state(_image_with_button((200, 170, 120)))
    assert present is False
    assert ready is False
    assert value == 0.0


def test_metrics_returns_ratio_and_value():
    ratio, value = fishing_button_metrics(_image_with_button((20, 120, 230)))
    assert ratio == 1.0
    assert value >= 200

# -*- coding: utf-8 -*-
"""当前位置坐标文本解析测试（不连设备）"""
from tasks.GameUi.world.map import MapNavigation


def test_normal_coordinate_with_comma():
    assert MapNavigation.map_parse_location('沼泽427,59') == ('沼泽', 427, 59)


def test_other_separators():
    assert MapNavigation.map_parse_location('古碑林70;112') == ('古碑林', 70, 112)


def test_extra_separator_is_not_parsed_as_first_two_groups():
    # 真机 OCR 误识：世界之巅221,156 -> 世界之巅221:1:56，不能解析成 (221, 1)
    assert MapNavigation.map_parse_location('世界之巅221:1:56') == ('世界之巅', 221, 156)


def test_extra_separators_use_hint_when_ambiguous():
    # 12345 既可拆成 (12,345) 也可拆成 (123,45)，有 hint 时选离上次位置近的
    assert MapNavigation.map_parse_location(
        '世界之巅12:3:45', hint=('世界之巅', 120, 40)) == ('世界之巅', 123, 45)


def test_missing_separator_uses_hint():
    assert MapNavigation.map_parse_location(
        '世界之巅221156', hint=('世界之巅', 221, 156)) == ('世界之巅', 221, 156)


def test_unparseable_text_returns_none():
    assert MapNavigation.map_parse_location('读不出来') is None
    assert MapNavigation.map_parse_location('世界之巅1234567') is None

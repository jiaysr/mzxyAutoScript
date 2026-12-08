# -*- coding: utf-8 -*-
"""限时活动-钓鱼 配置/菜单测试（不连设备）"""
from module.config.config_manual import ConfigManual
from module.config.config_menu import ConfigMenu
from module.config.config_model import ConfigModel
from pydantic import ValidationError
import pytest

from tasks.GameUi.core.utils import UiUtils
from tasks.LimitedTime.Fishing.config import Fishing, FishingConfig, parse_coord


def test_default_config():
    cfg = Fishing()
    assert cfg.scheduler.enable is False
    assert cfg.scheduler.priority == 5
    assert cfg.fishing_config.join_13_15 is True
    assert cfg.fishing_config.join_22_15 is True
    assert cfg.fishing_config.fishing_coord == '128,207'


def test_fishing_coord_parsing_and_normalization():
    assert parse_coord('128,207') == (128, 207)
    assert parse_coord(' 150， 180 ') == (150, 180)
    assert FishingConfig(fishing_coord='150, 180').fishing_coord == '150,180'
    with pytest.raises(ValueError):
        parse_coord('abc')
    with pytest.raises(ValidationError):
        FishingConfig(fishing_coord='abc')


def test_config_model_registers_fishing():
    model = ConfigModel()
    assert isinstance(model.fishing, Fishing)


def test_menu_has_limited_time_group():
    menu = ConfigMenu().gui_menu_list
    assert menu['限时活动'] == ['Fishing']


def test_scheduler_priority_is_last():
    names = [name.strip() for name in ConfigManual.SCHEDULER_PRIORITY.split('>')
             if name.strip()]
    assert names[-1] == 'Fishing'
    assert 'AutoTask' in names
    assert names.index('Fishing') > names.index('AutoTask')


def test_higher_priority_names_exclude_self():
    class FakeFishing(UiUtils):
        SCHEDULER_NAME = 'Fishing'

    names = FakeFishing.higher_priority_task_names()
    assert 'Fishing' not in names
    assert 'Restart' in names
    assert 'AutoTask' in names
    assert names[-1] == 'MikuXianjing'


def test_gui_schema_contains_framework_groups():
    schema = Fishing().model_json_schema()
    assert 'scheduler' in schema['properties']
    assert 'fishing_config' in schema['properties']

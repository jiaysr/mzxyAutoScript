# -*- coding: utf-8 -*-
"""限时活动-野外雪人 配置/菜单测试（不连设备）

雪人活动已结束：任务源码保留，但不再注册到 ConfigModel / 菜单 / 调度优先级。
"""
from module.config.config_manual import ConfigManual
from module.config.config_menu import ConfigMenu
from module.config.config_model import ConfigModel
from tasks.LimitedTime.WildSnowman.config import WildSnowman, WildSnowmanMap


def test_default_config():
    cfg = WildSnowman()
    snowman = cfg.wild_snowman_config
    assert snowman.map_name == WildSnowmanMap.LINGDAO
    assert snowman.battle_coord == '251,175'
    assert snowman.battle_tolerance == 5
    assert snowman.heal_repair_interval_minutes == 40
    assert '陵鱼' in snowman.target_names
    assert '陵魚' in snowman.target_names
    assert '可爱雪人' in snowman.target_names
    assert '可愛雪人' in snowman.target_names
    assert snowman.auto_accept_team is False
    assert snowman.team_names == ''
    assert cfg.battle_config.battle_preset == 'default'
    assert cfg.battle_config.use_normal_attack is False
    assert not hasattr(cfg.battle_config, 'fast_relock')
    assert cfg.scheduler.enable is False
    assert cfg.scheduler.priority == 100


def test_only_lingdao_map_is_supported_for_now():
    # 沼泽暂不开放：万事通定点未录入，无法完成治疗/修理
    assert [item.value for item in WildSnowmanMap] == ['域外灵岛']


def test_wild_snowman_is_retired_from_active_tasks():
    # 活动结束：配置模型/菜单/调度优先级都不再出现，重跑活动时再加回去
    model = ConfigModel()
    assert not hasattr(model, 'wild_snowman')
    assert 'WildSnowman' not in ConfigMenu().gui_menu_list.get('限时活动', [])
    names = [name.strip() for name in ConfigManual.SCHEDULER_PRIORITY.split('>')
             if name.strip()]
    assert 'WildSnowman' not in names

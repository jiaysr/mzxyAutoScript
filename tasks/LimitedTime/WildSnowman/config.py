# This Python file uses the following encoding: utf-8
"""
限时活动-野外雪人 配置（WildSnowman）

活动已结束：本任务已从 ConfigModel / 菜单 / 调度优先级摘除，源码保留，
活动回归时把 config_model、config_menu、ConfigManual.SCHEDULER_PRIORITY 的注册加回去即可。
"""
from enum import Enum

from pydantic import BaseModel, Field

from tasks.Component.battle_config import BattleTaskConfig
from tasks.Component.config_base import ConfigBase
from tasks.Component.config_scheduler import Scheduler


class WildSnowmanScheduler(Scheduler):
    """野外雪人优先级最低，只作为空闲时的持续挂机任务"""
    priority: int = Field(default=100, description='priority_help')


class WildSnowmanMap(str, Enum):
    """
    野外雪人打怪地图。

    沼泽暂不开放：万事通定点还没录入，治疗/修理无法在小地图上完成。
    补录后在这里加 `SWAMP = '沼泽'` 即可。
    """
    LINGDAO = '域外灵岛'


class WildSnowmanConfig(BaseModel):
    # 打怪地图：目前只开放域外灵岛（沼泽万事通点位未录入）
    map_name: WildSnowmanMap = Field(
        default=WildSnowmanMap.LINGDAO,
        title='打怪地图',
        description='野外雪人打怪地图（暂只支持域外灵岛；沼泽万事通点位未录入）')
    # 打怪基准坐标：进图/复活后先走到这里
    battle_coord: str = Field(default='251,175', description='打怪基准坐标 x,y（角色站这里循环打怪）')
    # 基准坐标容差
    battle_tolerance: int = Field(default=5, ge=1, le=10, description='打怪基准坐标容差')
    # 每打怪多少分钟治疗并修理一次
    heal_repair_interval_minutes: int = Field(
        default=40, ge=5, le=240,
        description='每打怪多少分钟治疗并修理一次（死亡复活后重新计时，掉线重启不重置）')
    # 战斗目标白名单：逗号分隔，兼容简繁体
    target_names: str = Field(
        default='陵鱼,陵魚,可爱雪人,可愛雪人',
        description='只打这些目标，逗号分隔（陵鱼,陵魚,可爱雪人,可愛雪人）')
    # 是否自动接受组队邀请（接受后任务结束/让路时会主动退队）
    auto_accept_team: bool = Field(
        default=False,
        description='勾选后自动接受任意成员的组队邀请（不读取邀请人名称）')
    # 指定组队名单：未勾选自动接受时生效，按邀请人名称匹配；留空表示不接受组队
    team_names: str = Field(
        default='',
        description='未勾选自动接受组队时生效：按邀请人名称匹配，逗号分隔；留空表示不接受组队邀请')


class WildSnowman(ConfigBase):
    scheduler: WildSnowmanScheduler = Field(default_factory=WildSnowmanScheduler)
    wild_snowman_config: WildSnowmanConfig = Field(default_factory=WildSnowmanConfig)
    battle_config: BattleTaskConfig = Field(default_factory=BattleTaskConfig)

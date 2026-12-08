# This Python file uses the following encoding: utf-8
"""
限时活动-钓鱼 配置（Fishing）

活动每天两场；钓鱼点坐标可在任务配置里改（使用小地图坐标寻路）。
"""
import re

from pydantic import BaseModel, Field, field_validator

from tasks.Component.config_base import ConfigBase
from tasks.Component.config_scheduler import Scheduler


COORD_PATTERN = re.compile(r'\s*(\d{1,4})\s*[,，]\s*(\d{1,4})\s*')


def parse_coord(value: str) -> tuple[int, int]:
    """解析任务配置里的 x,y 坐标（兼容中文逗号和空格）"""
    match = COORD_PATTERN.fullmatch(str(value or ''))
    if not match:
        raise ValueError('坐标格式应为 x,y，例如 128,207')
    return int(match.group(1)), int(match.group(2))


class FishingConfig(BaseModel):
    """钓鱼玩法参数"""
    # 每天两场，默认都参加；只参加一场时取消勾选另一场
    join_13_15: bool = Field(
        default=True, title='13:15-13:35',
        description='fishing_join_13_15_help')
    join_22_15: bool = Field(
        default=True, title='22:15-22:35',
        description='fishing_join_22_15_help')
    # 钓鱼按钮出现的坐标；地图数据在 tasks/GameUi/world/map_coordinate/maps.json
    fishing_coord: str = Field(
        default='128,207', title='钓鱼点坐标',
        description='fishing_coord_help')

    @field_validator('fishing_coord')
    @classmethod
    def _normalize_coord(cls, value: str) -> str:
        x, y = parse_coord(value)
        return f'{x},{y}'


class Fishing(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    fishing_config: FishingConfig = Field(default_factory=FishingConfig)

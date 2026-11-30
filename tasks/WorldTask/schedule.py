# -*- coding: utf-8 -*-
"""
世界任务排期：开放世界每天 09:00 开门、24:00 关门

- server_update != 09:00:00：正常结束后强制排到当前日期 + delay_date（默认 1 天）
  的设定时间；设定时间在 [09:00, 24:00) 外时自动改为 09:00。
- server_update == 09:00:00：走正常时间设置，即当前时刻 + 成功/失败间隔后再夹进窗口。
- 被提前叫醒（手动运行、别的任务 task_call）而窗口没开：排到当天设置的时间；
  设置的时间不在开放窗口内则排到当天 09:00，不做任何游戏内操作。

这里只放纯函数，不依赖设备/配置，方便直接跑单测。
"""
import random
from datetime import datetime, time, timedelta

# 开放世界开放时段：[09:00, 24:00)
OPEN_HOUR = 9
CLOSE_HOUR = 24

WINDOW_START_MINUTE = OPEN_HOUR * 60
WINDOW_END_MINUTE = CLOSE_HOUR * 60
# 窗口长度（秒），浮动时间不能把排期甩出窗口
WINDOW_SECONDS = (WINDOW_END_MINUTE - WINDOW_START_MINUTE) * 60


def minute_of_day(moment: datetime) -> int:
    """当天的第几分钟（00:00 -> 0）"""
    return moment.hour * 60 + moment.minute


def in_open_world(moment: datetime) -> bool:
    """这一刻开放世界开没开门"""
    return WINDOW_START_MINUTE <= minute_of_day(moment) < WINDOW_END_MINUTE


def time_in_open_world(value: time) -> bool:
    """配置的时刻是否在开放窗口内，09:00 生效，24:00 不在窗口内"""
    minute = value.hour * 60 + value.minute
    return WINDOW_START_MINUTE <= minute < WINDOW_END_MINUTE


def normalize_server_update(server_update: time) -> time:
    """开放窗口外的时间统一改为 09:00，窗口内保持原值"""
    if time_in_open_world(server_update):
        return server_update
    return time(hour=OPEN_HOUR)


def open_world_start(moment: datetime, next_day: bool = False) -> datetime:
    """moment 当天（或次日）的开门时刻 09:00:00"""
    day = moment + timedelta(days=1) if next_day else moment
    return day.replace(hour=OPEN_HOUR, minute=0, second=0, microsecond=0)


def clamp_to_open_world(moment: datetime, float_seconds: int = 0) -> datetime:
    """
    把时间夹进开放世界时段：不在窗口内就顺延到最近的一次开门（09:00）

    10:00 -> 10:00（窗口内，不变）
    07:00 -> 当天 09:00
    23:59 -> 23:59（窗口内，不变）

    :param float_seconds: 被夹到 09:00 整时随机后移的秒数（对应排期的浮动时间），
                          0 表示不浮动。只在「夹到开门时刻」时才浮动，避免所有任务同一秒启动。
    """
    if in_open_world(moment):
        return moment
    # 关门之后再醒来（CLOSE_HOUR 改成 24 以外的值时才会发生）要顺延到次日
    after_close = minute_of_day(moment) >= WINDOW_END_MINUTE
    clamped = open_world_start(moment, next_day=after_close)
    if float_seconds > 0:
        clamped += timedelta(seconds=random.randint(0, min(int(float_seconds), WINDOW_SECONDS - 1)))
    return clamped


def next_run_after(start: datetime, interval: timedelta, float_seconds: int = 0) -> datetime:
    """start + interval，再夹进开放世界时段（保留给其它调用方使用）"""
    return clamp_to_open_world(start + interval, float_seconds=float_seconds)


def run_at_server_update(moment: datetime, server_update: time,
                         float_seconds: int = 0) -> datetime:
    """moment 当天按 server_update 排期；开放窗口外自动改为 09:00"""
    normalized = normalize_server_update(server_update)
    candidate = datetime.combine(moment.date(), normalized)
    # 与原有规则一致：只有被调整到 09:00 时才使用 float_time 随机后移。
    if normalized != server_update and float_seconds > 0:
        candidate += timedelta(seconds=random.randint(0, min(int(float_seconds), WINDOW_SECONDS - 1)))
    return candidate


def next_run_at_server_update(moment: datetime, server_update: time,
                              delay_date: int = 1, float_seconds: int = 0) -> datetime:
    """当前日期 + delay_date 天后，按 server_update 运行；窗口外自动改为 09:00"""
    return run_at_server_update(moment + timedelta(days=delay_date),
                                server_update, float_seconds)


def next_world_task_run(moment: datetime, server_update: time, interval: timedelta,
                        delay_date: int = 1, float_seconds: int = 0) -> datetime:
    """
    世界任务排期：
    - 09:00:00 是默认值，走正常间隔排期；
    - 其它时间强制使用 delay_date 天后的设定时间，窗口外自动改为 09:00。
    """
    if server_update == time(hour=9):
        return next_run_after(moment, interval, float_seconds)
    return next_run_at_server_update(moment, server_update, delay_date, float_seconds)

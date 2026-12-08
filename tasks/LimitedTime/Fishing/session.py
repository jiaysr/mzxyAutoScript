# This Python file uses the following encoding: utf-8
"""
钓鱼活动时段计算（纯逻辑，不连设备）

活动每天两场：
- 13:15-13:35
- 22:15-22:35
配置里分别开关，两场都勾选就两场都参加。
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta


@dataclass(frozen=True)
class FishingSession:
    field: str
    name: str
    start: time
    end: time


SESSIONS = (
    FishingSession('join_13_15', '13:15-13:35', time(13, 15), time(13, 35)),
    FishingSession('join_22_15', '22:15-22:35', time(22, 15), time(22, 35)),
)


def selected_sessions(config) -> list[FishingSession]:
    """配置里勾选的场次"""
    return [session for session in SESSIONS
            if bool(getattr(config, session.field, False))]


def session_bounds(session: FishingSession, day: date) -> tuple[datetime, datetime]:
    """某一天的场次起止时间"""
    return datetime.combine(day, session.start), datetime.combine(day, session.end)


def active_session(config, now: datetime = None) -> FishingSession | None:
    """当前正在开放的场次（含开始、不含结束）"""
    now = now or datetime.now()
    for session in selected_sessions(config):
        start, end = session_bounds(session, now.date())
        if start <= now < end:
            return session
    return None


def next_session_start(config, now: datetime = None) -> datetime | None:
    """下一次勾选场次的开始时间；没有勾选任何场次返回 None"""
    now = now or datetime.now()
    candidates = []
    for session in selected_sessions(config):
        start, end = session_bounds(session, now.date())
        if now < start:
            candidates.append(start)
        elif now >= end:
            candidates.append(start + timedelta(days=1))
        else:
            # 当前正在场次内：本场已经开始了，下一场是明天
            candidates.append(start + timedelta(days=1))
    return min(candidates) if candidates else None

# This Python file uses the following encoding: utf-8
"""
限时活动-钓鱼（Fishing）

活动每天两场（配置里可分别勾选，默认两场都参加）：
- 13:15-13:35
- 22:15-22:35

流程：
1. 判断当前时间是否在勾选的场次内；不在就排到下一场
2. 进入活动地图「钓鱼广场」：
   右上角菜单 -> 限时图标 -> 顶部「渔乐无穷」tab -> 「前往钓鱼」
3. 用小地图坐标寻路走到任务配置的钓鱼点（默认 128,207，数据在
   tasks/GameUi/world/map_coordinate/maps.json）
4. 在活动时间内循环点击 581,508,117,119 区域的钓鱼按钮：
   亮色 = 可点击；暗色 = 冷却中，等亮起再点
5. 时间结束后传送到「建木城外」离开活动地图
6. 阵亡复活 / 掉线重启后不重跑整个任务：先判断是否还在钓鱼广场，
   不在就重新进入活动地图，然后回到配置的钓鱼点继续钓鱼
7. 本任务不给其它任务让路，一直运行到当前场次结束

活动地图只用于钓鱼，不涉及战斗；死亡/掉线由 GlobalGame 统一复活/重启后
通过 FishingResume 通知本任务续跑。
"""
from datetime import datetime, timedelta
from time import monotonic

from module.base.timer import Timer
from module.exception import GameStuckError, TaskEnd, TaskFailed
from module.logger import logger
from tasks.GameUi.game_ui import GameUi
from tasks.LimitedTime.Fishing.assets import FishingAssets
from tasks.LimitedTime.Fishing.button import fishing_button_state
from tasks.LimitedTime.Fishing.config import parse_coord
from tasks.LimitedTime.Fishing.session import (active_session,
                                                next_session_start,
                                                selected_sessions,
                                                session_bounds)


class FishingResume(Exception):
    """阵亡/掉线后的续跑信号：由截图钩子抛出，主流程捕获后重新进图"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class FishingNotOpen(Exception):
    """游戏提示当前不是钓鱼活动时间"""
    pass


class ScriptTask(GameUi, FishingAssets):
    SCHEDULER_NAME = 'Fishing'
    name = '钓鱼'

    FISHING_MAP = '钓鱼广场'
    # 到达钓鱼点的坐标容差（格）
    FISHING_POSITION_TOLERANCE = 3
    # 钓鱼按钮区域（见 button.py）
    FISHING_BUTTON_ROI = (581, 508, 117, 119)

    # 进入活动地图 / 等待地图切换的超时（秒）
    ENTER_TIMEOUT = 40
    # 离开活动地图的目标地点
    LEAVE_LOCATION = '建木城外'
    # 点击钓鱼按钮的节奏（秒）
    CLICK_INTERVAL = 0.35
    # 钓鱼过程中重新检查位置的间隔（秒）
    POSITION_CHECK_INTERVAL = 15
    # 失败后同一场次内的重试间隔（秒）；离场次结束不足 1 分钟就不再重试
    RETRY_SECONDS = 60

    def run(self) -> None:
        logger.hr('钓鱼')
        self._session = None
        self._session_end: datetime = None
        self._last_button_state = None
        self._click_count = 0
        success = False
        try:
            self.fishing_flow()
            success = True
        except FishingNotOpen as e:
            logger.warning(e)
        finally:
            # 正常/异常都重排，避免 next_run 停在过去霸占调度。
            # 阵亡/掉线不调用 rerun_task，所以不会被 _rerun_requested 拦截。
            target = self.next_run_target(success)
            if target is None:
                self.set_next_run(task='Fishing', success=success, finish=True)
            else:
                self.set_next_run(task='Fishing', target=target, success=None,
                                  finish=True, server=False)
        raise TaskEnd('Fishing')

    # ---------------------------------------------------------------- 时段
    def next_run_target(self, success: bool) -> datetime | None:
        """下一次运行时间：失败时优先在当前场次内重试，否则排到下一场"""
        config = self.config.fishing.fishing_config
        now = datetime.now()
        if self._session is not None and not success and self._session_end is not None:
            retry = now + timedelta(seconds=self.RETRY_SECONDS)
            if retry < self._session_end - timedelta(seconds=60):
                logger.attr('Fishing retry', retry)
                return retry
        target = next_session_start(config, now)
        if target is None:
            logger.warning('钓鱼没有勾选任何场次（13:15 / 22:15）')
        return target

    # ---------------------------------------------------------------- 主流程
    def fishing_flow(self) -> None:
        config = self.config.fishing.fishing_config
        now = datetime.now()
        session = active_session(config, now)
        if session is None:
            target = next_session_start(config, now)
            logger.info(f'当前不在钓鱼活动时段，排到下一场：{target}')
            return

        start, end = session_bounds(session, now.date())
        self._session = session
        self._session_end = end
        logger.attr('Fishing session', f'{session.name} ({start:%H:%M}-{end:%H:%M})')
        logger.attr('Fishing selected sessions',
                    ', '.join(item.name for item in selected_sessions(config)) or '-')

        while datetime.now() < end:
            try:
                self.ensure_in_activity_map()
                if datetime.now() >= end:
                    break
                self.ensure_fishing_position()
                self.fishing_loop(end)
                break
            except FishingResume as e:
                logger.warning(f'钓鱼流程被中断（{e.reason}），重新进图后继续')

        try:
            self.leave_activity_map()
        except FishingResume as e:
            logger.warning(f'离场时被中断（{e.reason}），人物已经不在活动地图，跳过离场')

    # ---------------------------------------------------------------- 进图
    def ensure_in_activity_map(self) -> bool:
        """确保人物在钓鱼广场；不在就走进图流程"""
        if self.map_in_location(self.FISHING_MAP):
            return True

        logger.info('人物不在钓鱼广场，进入活动地图')
        last_error = None
        for attempt in range(3):
            try:
                self.enter_fishing_map()
                if self.map_in_location(self.FISHING_MAP):
                    return True
            except (GameStuckError, TaskFailed) as e:
                last_error = e
                logger.warning(f'进入钓鱼广场失败（{attempt + 1}/3）：{e}')
            self.device.sleep(2)
        raise GameStuckError(f'无法进入钓鱼广场：{last_error}')

    def enter_fishing_map(self) -> None:
        """主页面 -> 右上角菜单 -> 限时 -> 渔乐无穷 -> 前往钓鱼"""
        logger.hr('Enter fishing map')
        self.open_limited_time_page()

        if not self.ui_limited_time_tab_click('渔乐无穷', max_swipe=4):
            self.close_limited_time_popup()
            raise GameStuckError('限时活动页没有找到「渔乐无穷」tab')

        # 页面切换有动画：等「前往钓鱼」出现，没出现就再点一次 tab
        if not self.wait_until_appear(self.I_FISHING_ENTER, wait_time=5):
            logger.warning('「前往钓鱼」按钮未出现，重新点击渔乐无穷 tab')
            if (not self.ui_limited_time_tab_click('渔乐无穷', max_swipe=2)
                    or not self.wait_until_appear(self.I_FISHING_ENTER, wait_time=5)):
                self.close_limited_time_popup()
                raise GameStuckError('「前往钓鱼」按钮没有出现')

        timer = Timer(self.ENTER_TIMEOUT).start()
        while not timer.reached():
            self.screenshot()
            if self.dialog_appear(self.O_DIALOG_TEXT, '不是钓鱼活动开启的时间'):
                logger.warning('游戏提示当前不是钓鱼活动开启时间')
                raise FishingNotOpen('当前不是钓鱼活动开启时间')
            if self.map_in_location(self.FISHING_MAP):
                logger.info('已进入钓鱼广场')
                return
            # 可能有一次确认弹窗/按钮延迟，持续点「前往钓鱼」直到地图切换
            if self.appear(self.I_FISHING_ENTER):
                x, y = self.I_FISHING_ENTER.coord()
                self.device.click(x=x, y=y, control_name=self.I_FISHING_ENTER.name)
            self.device.sleep(1)
        raise GameStuckError('点击「前往钓鱼」后没有进入钓鱼广场')

    def limited_time_page_visible(self) -> bool:
        """当前是否已经打开了限时活动弹窗（OCR 能读到顶部 tab）"""
        self.screenshot()
        for item in self.ui_limited_time_tab_ocr():
            if (self.ocr_name_match(item.ocr_text, '渔乐无穷')
                    or self.ocr_name_match(item.ocr_text, '吸灵活动')):
                return True
        return False

    def wait_until_limited_time_page(self, timeout: float = 5) -> bool:
        """等待限时活动弹窗展开"""
        timer = Timer(timeout).start()
        while not timer.reached():
            if self.limited_time_page_visible():
                return True
            self.device.sleep(0.3)
        return False

    def open_limited_time_page(self) -> None:
        """打开限时活动弹窗；点菜单图标没反应时重试并兜底点记录的中心"""
        if self.limited_time_page_visible():
            return

        for attempt in range(3):
            if not self.ui_menu_click(self.I_LIMITED_TIME_ICON, timeout=8):
                logger.warning(f'右上角菜单中没有找到限时图标（{attempt + 1}/3）')
                self.device.sleep(1)
                continue
            if self.wait_until_limited_time_page(timeout=4):
                return

            # 模板匹配的中心可能落在图标边缘，兜底点素材记录区域的中心
            x, y = self.C_LIMITED_TIME_ICON.coord()
            logger.info(f'限时活动页未打开，兜底点击图标中心 ({x},{y})')
            self.device.click(x=x, y=y,
                              control_name=self.C_LIMITED_TIME_ICON.name)
            if self.wait_until_limited_time_page(timeout=4):
                return
            logger.warning(f'限时活动页仍未打开（{attempt + 1}/3）')
            self.device.sleep(1)
        raise GameStuckError('无法打开限时活动弹窗')

    def close_limited_time_popup(self) -> None:
        """点击活动弹窗右上角关闭按钮，等待弹窗消失"""
        x, y = self.C_ACTIVITY_CLOSE.coord()
        self.device.click(x=x, y=y, control_name=self.C_ACTIVITY_CLOSE.name)
        self.device.sleep(0.5)

    # ---------------------------------------------------------------- 走到钓鱼点
    def ensure_fishing_position(self) -> bool:
        """确保人物在配置的钓鱼点；不在就先回到活动地图再寻路"""
        target = parse_coord(self.config.fishing.fishing_config.fishing_coord)
        location = self.map_move_read_pos()
        if location is None:
            logger.warning('读取当前位置失败，跳过本次位置检查')
            return False
        map_name, x, y = location
        if not self.map_name_match(map_name, self.FISHING_MAP):
            self.ensure_in_activity_map()
            return True
        if (abs(x - target[0]) <= self.FISHING_POSITION_TOLERANCE
                and abs(y - target[1]) <= self.FISHING_POSITION_TOLERANCE):
            return True

        logger.info(f'移动到钓鱼点 {target}（当前 {map_name}{x},{y}）')
        last_error = None
        for attempt in range(2):
            try:
                self.map_go_to_coordinate(
                    target[0], target[1],
                    map_name=self.FISHING_MAP,
                    timeout=120,
                    tolerance=self.FISHING_POSITION_TOLERANCE,
                    no_progress_timeout=8,
                    stable_time=2,
                )
                return True
            except TaskFailed as e:
                last_error = e
                logger.warning(f'移动到钓鱼点失败（{attempt + 1}/2）：{e}')
                self.device.sleep(2)
        raise GameStuckError(f'无法移动到钓鱼点 {target}：{last_error}')

    # ---------------------------------------------------------------- 钓鱼循环
    def fishing_loop(self, end: datetime) -> None:
        """在当前场次结束前循环点击钓鱼按钮"""
        last_position_check = monotonic()
        while datetime.now() < end:
            if monotonic() - last_position_check >= self.POSITION_CHECK_INTERVAL:
                try:
                    self.ensure_fishing_position()
                except GameStuckError as e:
                    logger.warning(f'位置检查失败：{e}')
                last_position_check = monotonic()
            self.click_fishing_button()

    def click_fishing_button(self) -> None:
        """按钮亮起就点，冷却中/未出现就等下一轮"""
        self.screenshot()
        present, ready, value = fishing_button_state(
            self.device.image, roi=self.FISHING_BUTTON_ROI)
        state = (present, ready)
        if state != self._last_button_state:
            if not present:
                logger.info('钓鱼按钮尚未出现，等待')
            elif ready:
                logger.info(f'钓鱼按钮可点击（亮度 {value:.0f}）')
            else:
                logger.info(f'钓鱼按钮冷却中（亮度 {value:.0f}）')
            self._last_button_state = state

        if not present:
            self.device.sleep(0.5)
            return
        if not ready:
            self.device.sleep(0.3)
            return

        x, y = self.C_FISHING_BUTTON.coord()
        self.device.click(x=x, y=y, control_name=self.C_FISHING_BUTTON.name, log=False)
        self._click_count += 1
        if self._click_count == 1 or self._click_count % 20 == 0:
            logger.info(f'已点击钓鱼按钮 {self._click_count} 次')
        self.device.sleep(self.CLICK_INTERVAL)

    # ---------------------------------------------------------------- 离场
    def leave_activity_map(self) -> None:
        """场次结束后传送到建木城外离开钓鱼广场"""
        if not self.map_in_location(self.FISHING_MAP):
            logger.info('人物不在钓鱼广场，无需离场')
            return

        logger.hr('Leave fishing map')
        for attempt in range(2):
            if self.map_teleport(self.LEAVE_LOCATION, timeout=90):
                logger.info(f'已离开钓鱼广场，传送到{self.LEAVE_LOCATION}')
                return
            logger.warning(f'传送到{self.LEAVE_LOCATION}失败（{attempt + 1}/2）')
            self.device.sleep(2)

        # 传送失败时兜底重启：重启后回到主页面，不会留在活动地图
        logger.warning('多次传送失败，重启游戏离开活动地图')
        self.ui_restart_game()

    # ---------------------------------------------------------------- 阵亡/掉线续跑
    def handle_death_resume(self) -> None:
        """
        阵亡复活后不重跑任务：抛信号回主流程，重新进图/回到钓鱼点继续
        """
        logger.warning('钓鱼途中阵亡，复活后重新进入活动地图继续')
        raise FishingResume('death')

    def handle_disconnect_resume(self) -> None:
        """
        掉线重启后不重跑任务：抛信号回主流程，先判断是否在活动地图
        """
        logger.warning('钓鱼途中掉线，重启后重新进入活动地图继续')
        raise FishingResume('disconnect')

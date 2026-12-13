# This Python file uses the following encoding: utf-8
"""
副本玩法 - 通用逻辑（DungeonBase）

所有具体副本共用的能力都放这里；具体副本（tasks/Dungeon/dungeons/*.py）继承
DungeonBase，只实现自己的差异，避免每个副本各写一套。

新增副本：
- 继承 DungeonBase，覆盖 name/FIELD/MAP_NAME 等，实现 run_once()
- 「准备主页面 / 外地图 / 治疗修理」等直接调用本类方法即可
"""
import time

import cv2
import numpy as np

from module.atom.click import RuleClick
from module.base.timer import Timer
from module.exception import (GameNotRunningError,
                              GamePageUnknownError,
                              GameStuckError,
                              TaskFailed)
from module.logger import logger
from tasks.Battle.target_action import ACTION_ATTACK
from tasks.Dungeon.assets import DungeonAssets
from tasks.Dungeon.counts import (FIELD_NAMES, config_counts,
                                  dungeon_name_matches, parse_dungeon_rows,
                                  parse_privilege_count)
from tasks.Dungeon.runner import DungeonAborted
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.pages.page import page_activity_dungeon, page_main
from tasks.WorldBoss.assets import WorldBossAssets


class DungeonRetry(Exception):
    """在副本地图**外**阵亡（传送 / 寻路 / 治疗 / 修理途中）：复活后重试当前这一局

    跟 `DungeonAborted` 的区别：
    - `DungeonAborted`：副本内死亡/被传出 = 这一局没通关，跳过该副本剩余次数；
    - `DungeonRetry`：连副本都没进去就被打死，次数并没消耗，重试当前这一局。
    例：真机 2026-11-16 02:01 传送途中被玩家打死，复活在域外灵岛，
    而 `map_teleport` 还在等「到牧野」——只能干等 60s 超时后整轮失败。
    """
    pass


class DungeonBase(GameUi, DungeonAssets):
    """副本通用基类：具体副本继承它并实现 run_once()"""

    # 副本名（子类覆盖，仅用于日志/提示）
    name: str = '副本'
    # 目标名 OCR 形近字别名（子类按副本覆盖）：{游戏名: (常见误读, ...)}
    BOSS_NAME_ALIASES: dict = {}

    # 左侧列表扫描：3 屏拿全（首屏 + 两次滚动），每屏滚约 3~4 行
    DUNGEON_SCROLL_START = (300, 520)
    DUNGEON_SCROLL_END = (300, 280)
    DUNGEON_SCAN_MAX_SCREENS = 3
    # 打开副本页后等列表动画结束，否则首屏 OCR 会漏掉下面几行
    DUNGEON_PAGE_SETTLE = 0.8

    # 左侧列表每行的点击位置（1280x720，真机实测 5 行）
    DUNGEON_ROW_X = 300
    # 选中行黄色描边：点击后用它的中心确认选中的就是目标行
    DUNGEON_SELECTED_ROW_TOLERANCE = 35
    DUNGEON_SELECTED_MIN_ROW_PIXELS = 100
    DUNGEON_CLICK_SETTLE = 0.6
    # 列表滑动有回弹，等它静止后再 OCR / 点击
    DUNGEON_SCROLL_SETTLE = 1.5
    # 右侧选中特征：真实选中都是 1.0；未录制副本最高只有 ~0.82，
    # 所以阈值提到 0.9 并把「第一名与第二名」拉开，避免把试炼误认成灵岛
    DUNGEON_FEATURE_MIN_SCORE = 0.9
    DUNGEON_FEATURE_MIN_MARGIN = 0.05

    def run(self) -> None:
        """任务入口由 ScriptTask 实现；具体副本只实现 run_once()。"""
        raise NotImplementedError(f'{type(self).__name__}.run is not implemented')

    def run_once(self) -> bool:
        """
        完成一次本副本（进图 -> 战斗/结算），成功返回 True。

        由具体副本类实现；调用前调度器只确认了剩余次数，具体副本从主地图
        自行进入，不依赖副本页的选中状态（选中只在重置时使用）。
        """
        raise NotImplementedError(f'{type(self).__name__}.run_once is not implemented')

    def battle_task_preset(self) -> str:
        """副任务的战斗预设读嵌套的 battle_config 组（共享实现只读任务根节点）"""
        battle = getattr(self.config.dungeon, 'battle_config', None)
        return str(getattr(battle, 'battle_preset', '') or '')

    # ---------------------------------------------------------------- 死亡处理
    def handle_death(self) -> None:
        """
        非副本地图死亡：复活后抛 `DungeonRetry`，由 `dungeon_run_once` 重试这一局

        副本地图里不会弹死亡框，角色死亡会自动离开副本，由
        dungeon_check_in_map / wait_location 检测后跳过该副本。
        """
        if not self.appear(self.I_DEATH_DIALOG):
            return
        logger.warning(f'[{self.name}] 副本外阵亡（传送/寻路途中），复活后重试这一局')
        self.revive()
        self.handle_death_resume()

    def handle_death_resume(self) -> None:
        """
        死亡复活 / 掉线重启后：退出当前这次尝试，交给 `dungeon_run_once` 重试

        不能「继续当前流程」：复活会把人送到城庄/复活点，而正在跑的
        `map_teleport` / `map_wait_arrive` 还在等上一个目标，只能干等到超时。
        """
        self.device.sleep(1.0)
        raise DungeonRetry(self.name)

    def dungeon_notify_uncleared(self) -> None:
        """副本内死亡/自动离开：推送「<副本名>未通关」，然后跳过该副本剩余次数"""
        title = f'{self.name}未通关'
        content = (f'<{self.config.config_name}> {self.name}副本未通关：'
                   f'角色在副本中死亡并自动离开，跳过该副本剩余次数')
        logger.warning(content)
        try:
            self.config.notifier.push(title=title, content=content)
        except Exception as e:
            logger.warning(f'Notify uncleared dungeon failed: {e}')
        raise DungeonAborted(title)

    def dungeon_check_in_map(self, map_name: str, image=None) -> None:
        """校验还在副本地图里；已经自动离开则视为死亡未通关"""
        location = self.map_current_location(image)
        if location is None:
            return
        if not self.map_name_match(location[0], map_name):
            logger.warning(f'Character left dungeon map [{map_name}], now {location}')
            self.dungeon_notify_uncleared()

    # ---------------------------------------------------------------- 副本次数
    def dungeon_open_page(self, timeout: int = 60) -> bool:
        """
        打开「活动-副本」页，并把左侧列表复位到顶部。

        切换「推荐 / 副本」子 tab **不会**复位列表（会保留上次滚到的位置），
        必须先关掉整个活动弹窗回到主页面，再重新进副本页。
        """
        logger.hr(f'[{self.name}] 打开副本页')
        self.ui_reset_current_page()
        # 当前在活动弹窗里时，ui_goto(page_main) 会点右上角 X 关掉整个弹窗
        if not self.ui_goto(page_main, timeout=timeout):
            logger.warning('Main page does not appear')
            return False
        if not self.ui_goto(page_activity_dungeon, timeout=timeout):
            logger.warning('Activity dungeon page does not appear')
            return False
        self.device.sleep(self.DUNGEON_PAGE_SETTLE)
        self.screenshot()
        return self.appear(self.I_PAGE_ACTIVITY_DUNGEON)

    # ---------------------------------------------------------------- 外地图入口
    # 入口点位来自真机实测；outer/entry 为 None 表示入口就在 base 主地图上（不用先进外地图）。
    # 琉璃幻境入口在忘川；仙居福地入口在骨牢。天渊灵岛/至尊巅峰暂不实现。
    DUNGEON_OUTER_ENTRIES = {
        'shayu_multi': {'base': '牧野', 'corner': 'top_right',
                        'entry': 'shayu_outer_entry', 'outer': '沙狱外'},
        'shayu_solo': {'base': '牧野', 'corner': 'top_right',
                       'entry': 'shayu_outer_entry', 'outer': '沙狱外'},
        'diyuling_multi': {'base': '万剑冢', 'corner': 'bottom_right',
                           'entry': 'diyuling_outer_entry', 'outer': '帝玉岭外'},
        'diyuling_solo': {'base': '万剑冢', 'corner': 'bottom_right',
                          'entry': 'diyuling_outer_entry', 'outer': '帝玉岭外'},
        'liuli_huanjing': {'base': '忘川', 'corner': None,
                           'entry': None, 'outer': None},
        'xianju_fudi': {'base': '骨牢', 'corner': None,
                        'entry': None, 'outer': None},
    }
    DUNGEON_ENTER_TIMEOUT = 60

    def dungeon_enter_shayu_outer(self) -> bool:
        """牧野 -> 沙狱外：小地图视口右上角，点 (846,515,27,26)"""
        return self.dungeon_enter_outer('shayu_multi')

    def dungeon_enter_diyuling_outer(self) -> bool:
        """万剑冢 -> 帝玉岭外：小地图视口右下角，点 (800,500,27,26)"""
        return self.dungeon_enter_outer('diyuling_multi')

    def dungeon_enter_outer(self, field: str) -> bool:
        """按配置字段进入副本外地图；没有外地图的（琉璃幻境）只确保在主地图"""
        info = self.DUNGEON_OUTER_ENTRIES.get(field)
        if info is None:
            logger.warning(f'No outer map recorded for dungeon [{field}]')
            return False
        if not info.get('outer'):
            # 入口直接在主地图：琉璃幻境在忘川，仙居福地在骨牢
            logger.hr(f'[{self.name}] 准备主地图 {info["base"]}')
            self.ui_reset_current_page()
            if not self.ui_goto(page_main, timeout=60):
                logger.warning('Main page does not appear')
                return False
            self.map_close_main_popup()
            location = self.map_current_location()
            if location and self.map_name_match(location[0], info['base']):
                logger.info(f'Already in base map [{info["base"]}]')
                return True
            return self.map_teleport(info['base'])
        if not info.get('entry'):
            logger.warning(f'Outer map entrance not recorded for dungeon [{field}] '
                           f'(base map: {info.get("base")})')
            return False
        click_rule = getattr(self, f'C_{info["entry"].upper()}', None)
        if click_rule is None:
            logger.warning(f'Missing click rule [{info["entry"]}] for dungeon [{field}]')
            return False
        return self._dungeon_enter_outer_map(info['base'], info['corner'],
                                             click_rule, info['outer'])

    def _dungeon_enter_outer_map(self, base: str, corner: str, click_rule,
                                 target: str, timeout: int = None) -> bool:
        """
        进入副本外地图：确保在 base 地图 -> 开小地图 -> 视口移到指定角落
        -> 点入口 -> 关小地图 -> 等地点名变成 target。
        """
        logger.hr(f'[{self.name}] 进入 {target}')
        timeout = timeout if timeout is not None else self.DUNGEON_ENTER_TIMEOUT
        self.ui_reset_current_page()
        if not self.ui_goto(page_main, timeout=60):
            logger.warning('Main page does not appear')
            return False
        self.map_close_main_popup()
        location = self.map_current_location()
        if location and self.map_name_match(location[0], target):
            logger.info(f'Already in [{target}], no need to re-enter')
            return True
        if location is None or not self.map_name_match(location[0], base):
            logger.info(f'Teleport to base map [{base}]')
            if not self.map_teleport(base):
                logger.warning(f'Unable to teleport to [{base}]')
                return False
            self.device.sleep(1.0)
            self.ui_reset_current_page()

        if not self.map_open_minimap():
            return False
        try:
            if not self.map_pan_to_corner(corner,
                                           max_drags=self.DUNGEON_PAN_MAX_DRAGS):
                return False
            logger.info(f'Click {target} entrance at {click_rule.roi_front}')
            self.click(click_rule)
            self.device.click_record_clear()
            self.device.sleep(0.5)
        finally:
            self.map_close_minimap()

        timer = Timer(timeout).start()
        while not timer.reached():
            self.device.stuck_record_clear()
            location = self.map_current_location()
            if location and self.map_name_match(location[0], target):
                logger.info(f'Entered [{target}] at {location[1]},{location[2]}')
                self.ui_reset_current_page()
                return True
            self.device.sleep(1)
        logger.warning(f'Enter [{target}] timeout, current {location}')
        return False

    # ---------------------------------------------------------------- 万事通治疗
    DUNGEON_HEALER_NAME = '万事通'
    DUNGEON_HEAL_OPTION = '治疗伤势'
    DUNGEON_HEALER_DIALOG_TIMEOUT = 30
    # 等这么久还没对话框，就检查目标是不是万事通，点攻击键交互
    DUNGEON_HEALER_INTERACT_AFTER = 5
    DUNGEON_HEALER_MAX_INTERACT = 3
    DUNGEON_HEAL_RESULT_TIMEOUT = 10
    # 副本外地图的小地图窗口比 Yuwai/SilverGiftBox 窄：NPC 列表文字在 x≈850~990，
    # 公共默认区域 (950,180,170,420) 会切掉名字前半截
    DUNGEON_NPC_LIST_REGION = (845, 165, 170, 480)
    # 已录点位的万事通位置：地图名 -> (点击规则名, 小地图视口要移到的角落)
    # 注意角落不一定是左下：骨牢的万事通在视口右上角
    DUNGEON_HEALER_MAPS = (
        ('沙狱外', 'shayu_healer_npc', 'bottom_left'),
        ('帝玉岭外', 'diyuling_healer_npc', 'bottom_left'),
        ('忘川', 'liuli_healer_npc', 'bottom_left'),
        ('骨牢', 'xianju_fudi_healer_npc', 'top_right'),
    )

    def dungeon_healer_target(self, map_name: str) -> tuple:
        """
        按当前地图取万事通点位

        :return: (点击规则 | None, 小地图视口角落 | None)；没录录过该地图返回 (None, None)
        """
        for name, rule_name, corner in self.DUNGEON_HEALER_MAPS:
            if self.map_name_match(map_name, name):
                return getattr(self, f'C_{rule_name.upper()}'), corner
        return None, None

    def dungeon_heal(self, retries: int = 1) -> bool:
        """
        找万事通 -> 打开对话 -> 点「治疗伤势」。
        :return: 治疗成功 True；治疗失败（如冷却中）或没找到对话框 False
        """
        logger.hr(f'[{self.name}] 治疗伤势')
        for attempt in range(retries + 1):
            if not self.dungeon_find_healer():
                logger.warning(f'Healer not found (attempt {attempt + 1}/{retries + 1})')
                continue
            if not self.dungeon_click_heal_option():
                logger.warning(f'Heal option not found (attempt {attempt + 1}/{retries + 1})')
                continue
            return self.dungeon_wait_heal_result()
        logger.warning('Heal failed after retries')
        return False

    def dungeon_repair_equipment(self) -> bool:
        """副本准备：复用背包「随身功能 -> 修理装备」的现有流程"""
        logger.hr(f'[{self.name}] 修理装备')
        return self.bag_repair_equipment()

    def dungeon_prepare_run(self, field: str) -> bool:
        """
        副本前准备：进外地图 -> 修理装备 -> 万事通治疗（先修后治）

        所有副本都走这一个入口，保证顺序一致（真机 2026-11-15 调整：
        原来先治疗再修理，现在先修后治）。
        修/治失败只记日志、不影响这一局：任一失败都不该直接放弃剩余次数。

        :param field: 配置字段（决定进哪张外地图）
        :return: 外地图是否到位（False 时调用方直接放弃这一局）
        """
        logger.hr(f'[{self.name}] 副本前准备')
        if not self.dungeon_enter_outer(field):
            return False
        if not self.dungeon_repair_equipment():
            logger.warning('Repair failed, continue this run')
        if not self.dungeon_heal():
            logger.warning('Heal failed, continue this run')
        return True

    def dungeon_find_healer(self) -> bool:
        """走到万事通身边并打开对话"""
        logger.info(f'Find healer [{self.DUNGEON_HEALER_NAME}]')
        self.ui_reset_current_page()
        if not self.ui_goto(page_main, timeout=60):
            logger.warning('Main page does not appear')
            return False
        self.map_close_main_popup()
        location = self.map_current_location()

        # 已录点位的副本地图：拖到对应角落直接点万事通
        click_rule, corner = (None, None)
        if location:
            click_rule, corner = self.dungeon_healer_target(location[0])

        if click_rule is not None:
            if not self.map_open_minimap():
                return False
            try:
                if not self.map_pan_to_corner(corner,
                                              max_drags=self.DUNGEON_PAN_MAX_DRAGS):
                    # 忘川这种大地图箭头判断不可靠，视口可能已经正确，继续点击
                    logger.warning(f'Minimap pan to {corner} failed, click healer anyway')
                logger.info(f'Click healer position {click_rule.roi_front}')
                self.click(click_rule)
                self.device.click_record_clear()
                self.device.sleep(0.5)
            finally:
                self.map_close_minimap()
            # 忘川等大地图自动寻路到万事通可能比较久，给 30s 等走到
            logger.info('Wait healer walk arrive (up to 30s)')
            self.map_wait_walk_arrive(stable_time=2, timeout=30)
        else:
            # 其它地图：小地图右侧 NPC 列表找「万事通」
            logger.info(f'Use minimap NPC list to find [{self.DUNGEON_HEALER_NAME}]')
            if not self.map_open_minimap_and_click_npc(
                    self.DUNGEON_HEALER_NAME, region=self.DUNGEON_NPC_LIST_REGION):
                return False

        return self.dungeon_wait_healer_dialog()

    def dungeon_wait_healer_dialog(self, timeout: int = None) -> bool:
        """等万事通对话框；长时间没出现且目标就是万事通时点攻击键交互"""
        timeout = timeout if timeout is not None else self.DUNGEON_HEALER_DIALOG_TIMEOUT
        timer = Timer(timeout).start()
        interact_timer = Timer(self.DUNGEON_HEALER_INTERACT_AFTER).start()
        interactions = 0
        while not timer.reached():
            self.screenshot()
            if self.appear(self.I_DUNGEON_HEALER_DIALOG):
                logger.info('Healer dialog appeared')
                return True
            if interactions < self.DUNGEON_HEALER_MAX_INTERACT and interact_timer.reached():
                target = self.ui_target_name()
                if not target:
                    # 忘川的万事通不会自动弹对话框；到点后先尝试锁定目标
                    logger.info('No target locked, click target button')
                    self.ui_close_menu()
                    self.ui_lock_target()
                    target = self.ui_target_name()
                logger.attr('Healer target', target or 'none')
                if target and self.ocr_name_match(target, self.DUNGEON_HEALER_NAME):
                    logger.info('Target is healer, click attack/interact')
                    self.battle_click_attack()
                    interactions += 1
                    interact_timer.reset()
                else:
                    interact_timer.reset()
            self.device.sleep(1)
        logger.warning('Healer dialog does not appear')
        return False

    def dungeon_click_heal_option(self, timeout: float = 5) -> bool:
        """在万事通对话框里 OCR 定位并点击「治疗伤势」"""
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            roi = self.O_DUNGEON_HEAL_DIALOG.roi
            results = self.O_DUNGEON_HEAL_DIALOG.detect_and_ocr(
                self.device.image, logDisplay=False)
            for item in results:
                text = item.ocr_text.strip()
                if '治疗' not in text and '伤势' not in text:
                    continue
                xs = [point[0] for point in item.box]
                ys = [point[1] for point in item.box]
                x = int((min(xs) + max(xs)) / 2 + roi[0])
                y = int((min(ys) + max(ys)) / 2 + roi[1])
                logger.info(f'Click heal option [{text}] at ({x},{y})')
                self.device.click(x=x, y=y, control_name='dungeon_heal_option')
                self.device.click_record_clear()
                return True
            self.device.sleep(0.3)
        logger.warning('Heal option not found in dialog')
        return False

    def dungeon_wait_heal_result(self, timeout: int = None) -> bool:
        """等治疗成功/失败提示并关闭：成功 True，失败 False"""
        timeout = timeout if timeout is not None else self.DUNGEON_HEAL_RESULT_TIMEOUT
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            if self.appear(self.I_DUNGEON_HEAL_SUCCESS):
                logger.info('Heal success')
                self.dungeon_close_heal_prompt(self.I_DUNGEON_HEAL_SUCCESS,
                                               self.C_DUNGEON_HEAL_SUCCESS_CLOSE)
                return True
            if self.appear(self.I_DUNGEON_HEAL_FAILURE):
                logger.warning('Heal failed: healed too frequently')
                self.dungeon_close_heal_prompt(self.I_DUNGEON_HEAL_FAILURE,
                                               self.C_DUNGEON_HEAL_FAILURE_CLOSE)
                return False
            self.device.sleep(0.5)
        logger.warning('Heal result prompt does not appear')
        return False

    def dungeon_close_heal_prompt(self, prompt_rule, close_rule: RuleClick) -> None:
        """点提示框右上角 X 关闭（成功/失败位置不同）"""
        for _ in range(5):
            self.screenshot()
            if not self.appear(prompt_rule):
                return
            x, y = close_rule.coord()
            self.device.click(x=x, y=y, control_name=close_rule.name)
            self.device.click_record_clear()
            self.device.sleep(0.4)

    # ---------------------------------------------------------------- 副本内通用
    DUNGEON_WALK_TOLERANCE = 5
    # Boss 点常贴地图边缘，自动寻路会被碰撞挡在附近，允许离目标稍远一点
    DUNGEON_BOSS_WALK_TOLERANCE = 20
    DUNGEON_WALK_TIMEOUT = 90
    # 忘川/琉璃等大地图，小地图视口需要拖更多次才能到角落（默认 4 次不够）
    DUNGEON_PAN_MAX_DRAGS = 10
    # 完成弹窗倒计时：1分钟/30秒/15秒，之后游戏自动把角色传出副本
    DUNGEON_AUTO_LEAVE_TIMEOUT = 70
    # 指定目标连续几次没锁到就判定被击杀（用户规则）
    DUNGEON_FIGHT_LOCK_SWITCH = 5
    # 单只 Boss 的**兜底放弃**时间（秒），不是战斗时长目标：
    # 目标一直锁着且可攻击、但一直不出完成/奖励弹窗时，靠它退出战斗循环，
    # 否则 `battle_queue_until` 会无限循环（没有其它上限）。
    # 默认 20 分钟：仙居福地的鑫实测要 3 分钟以上，180s 会误判超时。
    DUNGEON_FIGHT_TIMEOUT = 20 * 60
    # 战斗期间轮询地图名，离开副本地图即死亡
    DUNGEON_MAP_CHECK_INTERVAL = 3
    # 目标名 OCR 降频：开战时已校验过名字，战斗中不必每个技能轮次都重新识别
    DUNGEON_TARGET_NAME_CHECK_INTERVAL = 1.0

    def dungeon_wait_location(self, name: str, position: tuple = None,
                              tolerance: int = None, timeout: int = None,
                              abort_on_leave: bool = False) -> bool:
        """等人物到达指定地图/坐标；abort_on_leave=True 时离开副本地图视为死亡未通关"""
        tolerance = tolerance if tolerance is not None else self.DUNGEON_WALK_TOLERANCE
        timeout = timeout if timeout is not None else self.DUNGEON_WALK_TIMEOUT
        timer = Timer(timeout).start()
        location = None
        while not timer.reached():
            self.device.stuck_record_clear()
            location = self.map_current_location()
            if location:
                if abort_on_leave and not self.map_name_match(location[0], name):
                    logger.warning(f'Left dungeon map [{name}], now {location}')
                    self.dungeon_notify_uncleared()
                if self.map_name_match(location[0], name):
                    if position is None:
                        logger.info(f'Arrived at [{name}] {location[1]},{location[2]}')
                        return True
                    if (abs(location[1] - position[0]) <= tolerance
                            and abs(location[2] - position[1]) <= tolerance):
                        logger.info(f'Arrived at [{name}] {location[1]},{location[2]}')
                        return True
            self.device.sleep(1)
        logger.warning(f'Wait location [{name}] {position} timeout, last {location}')
        return False

    def dungeon_click_minimap_target(self, corner: str, click_rule) -> bool:
        """打开小地图、平移到指定角落、点击目标点，然后关掉小地图"""
        if not self.map_open_minimap():
            # 结算/奖励弹窗是模态的，会吃掉小地图入口的点击：2026-11-06 真机
            # 沙狱[单人] 的沙灵神奖励弹窗就是这样，连点 7 次入口都打不开小地图。
            # 先把已知弹窗关掉再重试一次，仍打不开才交给调用方。
            logger.info('Minimap does not open, close result popups and retry')
            self.dungeon_close_result_popups()
            self.device.sleep(0.5)
            if not self.map_open_minimap():
                return False
        try:
            if not self.map_pan_to_corner(corner,
                                           max_drags=self.DUNGEON_PAN_MAX_DRAGS):
                # 大地图的四边箭头不一定可靠，视口已正确时继续点击
                logger.warning(f'Minimap pan to {corner} failed, click target anyway')
            logger.info(f'Click minimap target {click_rule.roi_front}')
            self.click(click_rule)
            self.device.click_record_clear()
            self.device.sleep(0.5)
        finally:
            self.map_close_minimap()
        return True

    def dungeon_minimap_walk(self, corner: str, click_rule, target_map: str,
                             position: tuple = None, tolerance: int = None,
                             timeout: int = None, abort_on_leave: bool = False,
                             retries: int = 1, retry_action=None) -> bool:
        """
        在小地图上点目标位置，人物自动寻路过去，再确认到达。

        :param corner: 小地图视口要移到的角落（top_left/bottom_left/...）
        :param click_rule: 目标点位的点击规则
        :param target_map: 目标地点名（用于确认到达）
        :param position: 目标坐标；None = 只校验地点名
        :param abort_on_leave: 副本地图内移动时，离开该地图视为死亡未通关
        :param retries: 失败后重试次数（重新开小地图、重新点击）
        :param retry_action: 每次等待超时、重新点击前的回调；用于点到门后人物
                             完全没动时先摇杆挪一下（仙居福地进房间）
        """
        logger.hr(f'[{self.name}] 前往 {target_map} {position or ""}')
        tolerance = tolerance if tolerance is not None else self.DUNGEON_WALK_TOLERANCE
        location = self.map_current_location()
        if location and self.map_name_match(location[0], target_map):
            if position is None:
                logger.info(f'Already in [{target_map}]')
                return True
            if (abs(location[1] - position[0]) <= tolerance
                    and abs(location[2] - position[1]) <= tolerance):
                logger.info('Already at target position')
                return True
        if abort_on_leave:
            self.dungeon_check_in_map(target_map)

        for attempt in range(retries + 1):
            if not self.dungeon_click_minimap_target(corner, click_rule):
                return False
            if self.dungeon_wait_location(target_map, position, tolerance, timeout,
                                          abort_on_leave=abort_on_leave):
                return True
            if attempt < retries:
                logger.warning(f'Walk to [{target_map}] failed, retry {attempt + 1}/{retries}')
                if retry_action is not None:
                    retry_action()
                self.device.sleep(0.5)
        return False

    def dungeon_go_to_position(self, label: str, position: tuple,
                               map_name: str = None, timeout: int = 90,
                               tolerance: int = 3, lock_targets: list = None) -> bool:
        """
        按坐标走到目标点（小地图坐标寻路，`GameUi.map_go_to_coordinate`）

        房间 / 室内没有可点的小地图 Boss 图标时用这个：直接点那片地面，
        由游戏自动寻路过去。

        :param label: 日志用（例如 Boss 名）
        :param position: 目标坐标 (x, y)
        :param map_name: 目标地图名（传 OCR 读到那个不带括号的；None = 不校验）
        :param timeout: 寻路超时（秒）
        :param tolerance: 允许容差（格）
        :param lock_targets: 途中尝试锁定的目标名；锁到就提前结束寻路并返回 True
                             （游戏里锁定目标后点攻击会自动走到目标脚下，
                             不用非得走到坐标点）
        :return: 是否走到；`map_go_to_coordinate` 抛 TaskFailed 时返回 False
        """
        logger.hr(f'[{self.name}] 走到 [{label}] {position}')
        on_poll = None
        if lock_targets:
            def on_poll(_position=None):
                return self.dungeon_try_lock_target(lock_targets)

        try:
            reached = self.map_go_to_coordinate(int(position[0]), int(position[1]),
                                                map_name=map_name, timeout=timeout,
                                                tolerance=tolerance, on_poll=on_poll)
        except TaskFailed as e:
            logger.warning(f'走到 [{label}] {position} 失败：{e}')
            return False
        logger.info(f'已到 [{label}] {reached[1]},{reached[2]}'
                    f'（目标 {position[0]},{position[1]}）')
        return True

    def _dungeon_target_names(self, target_name) -> list:
        """展开任务级目标别名：梦魇兽 -> [梦魇兽, 梦魔兽]"""
        names = self._target_name_list(target_name)
        aliases = getattr(self, 'BOSS_NAME_ALIASES', {}) or {}
        result = []
        for name in names:
            result.append(name)
            result.extend(aliases.get(name, ()))
        return result

    def dungeon_try_lock_target(self, targets: list) -> bool:
        """寻路途中轻量尝试锁敌：先收菜单再检测，已锁且名字匹配返回 True，否则点一次「目标」切换"""
        self.ui_close_menu()
        image = self.screenshot()
        if self.ui_target_attackable(image):
            name = self.ui_target_name()
            if name and any(self.ocr_name_match(name, expected) for expected in targets):
                return True
        if not self.ui_lock_target():
            return False
        self.device.sleep(self.TARGET_LOCK_SWITCH_INTERVAL)
        image = self.screenshot()
        if not self.ui_target_attackable(image):
            return False
        name = self.ui_target_name()
        return bool(name) and any(self.ocr_name_match(name, expected)
                                  for expected in targets)

    def dungeon_walk_to_boss(self, boss_name: str, click_rule, dungeon_map: str,
                             position: tuple = None, corner: str = 'bottom_left',
                             tolerance: int = None, timeout: int = None,
                             retries: int = 1) -> bool:
        """
        点击小地图 Boss 点后一边寻路一边检测目标。

        识别到目标（含任务级别名）就立即返回，不再等坐标完全到达；走到目标
        附近也返回，交给 dungeon_fight_boss 锁敌开打。全程轮询地图名，离开
        副本地图按死亡未通关处理。
        """
        logger.hr(f'[{self.name}] 前往 {boss_name} {position or ""}')
        tolerance = tolerance if tolerance is not None else self.DUNGEON_BOSS_WALK_TOLERANCE
        timeout = timeout if timeout is not None else self.DUNGEON_WALK_TIMEOUT
        targets = self._dungeon_target_names(boss_name)
        self.dungeon_check_in_map(dungeon_map)
        self.ui_close_menu()

        location = self.map_current_location()
        if (location and self.map_name_match(location[0], dungeon_map)
                and position is not None
                and abs(location[1] - position[0]) <= tolerance
                and abs(location[2] - position[1]) <= tolerance):
            logger.info(f'Already near [{boss_name}]')
            return True

        for attempt in range(retries + 1):
            if not self.dungeon_click_minimap_target(corner, click_rule):
                return False
            timer = Timer(timeout).start()
            while not timer.reached():
                self.device.stuck_record_clear()
                location = self.map_current_location()
                if location and not self.map_name_match(location[0], dungeon_map):
                    logger.warning(f'Left dungeon map [{dungeon_map}], now {location}')
                    self.dungeon_notify_uncleared()
                image = self.screenshot()
                if self.dungeon_finish_visible(image):
                    logger.info('Dungeon finish popup appeared while walking')
                    return True
                if self.dungeon_boss_reward_visible(image=image):
                    logger.info('Boss reward popup appeared while walking, close it')
                    self.dungeon_close_boss_reward()
                    self.device.sleep(0.5)
                    continue
                if self.dungeon_try_lock_target(targets):
                    logger.info(f'Target [{boss_name}] locked while walking')
                    return True
                if (position is not None and location
                        and self.map_name_match(location[0], dungeon_map)
                        and abs(location[1] - position[0]) <= tolerance
                        and abs(location[2] - position[1]) <= tolerance):
                    logger.info(f'Arrived near [{boss_name}] {location[1]},{location[2]}')
                    return True
                self.device.sleep(0.5)
            if attempt < retries:
                logger.warning(f'Walk to [{boss_name}] failed, retry {attempt + 1}/{retries}')
        logger.warning(f'Walk to [{boss_name}] timeout, last {location}')
        return False

    def dungeon_finish_visible(self, image=None) -> bool:
        """
        副本完成弹窗是否可见。

        弹窗文案会随倒计时变化（你将在1分钟/30秒/15秒以后被传出副本），
        整句模板只认 1 分钟版，所以再匹配固定后缀「被传出副本」。
        """
        if image is None:
            self.screenshot()
            image = self.device.image
        return (self.I_DUNGEON_FINISH_POPUP.match(image)
                or self.I_DUNGEON_FINISH_SUFFIX.match(image))

    def dungeon_finish_detected(self, image=None) -> bool:
        """是否出现副本完成弹窗（1分钟/30秒/15秒任一倒计时）"""
        if image is None:
            self.screenshot()
            image = self.device.image
        return self.dungeon_finish_visible(image)

    # Boss 击杀奖励弹窗（「恭喜您成功击败XX获得以下奖励」+ 确定）：
    # 触发条件是「击杀后掉了贵重物品」，不绑定某个副本或 Boss —— 同一只 Boss 也
    # 有时弹、有时不弹（沙灵神/幽灵/梦魇兽/守墓人都见到过），所以不能按副本/Boss
    # 白名单登记，统一用世界首领的归属奖规则在基类默认处理；样式不同的再在子类覆盖。
    # 2026-11-06 02:31 真机：沙狱[单人]没接这两个规则，沙灵神奖励弹窗一直盖着
    # 小地图入口 —— 锁敌点不动「目标」、连点 7 次小地图也打不开，最后
    # 「Unable to walk to boss [舞娘]」-> Run failed，整轮副本（帝玉岭/琉璃）全被跳过。
    def dungeon_boss_reward_rule(self):
        return WorldBossAssets.I_BOSS_REWARD

    def dungeon_boss_reward_close_rule(self):
        return WorldBossAssets.C_BOSS_REWARD_CLOSE

    def dungeon_boss_reward_visible(self, image=None) -> bool:
        rule = self.dungeon_boss_reward_rule()
        if rule is None:
            return False
        if image is None:
            self.screenshot()
            image = self.device.image
        return rule.match(image)

    def dungeon_close_boss_reward(self) -> bool:
        """关闭 Boss 击杀奖励弹窗（默认复用 WorldBoss 的「确定」按钮）"""
        close_rule = self.dungeon_boss_reward_close_rule()
        if close_rule is None:
            return True
        for _ in range(5):
            self.screenshot()
            if not self.dungeon_boss_reward_visible():
                return True
            x, y = close_rule.coord()
            self.device.click(x=x, y=y, control_name=close_rule.name)
            self.device.click_record_clear()
            self.device.sleep(0.4)
        return not self.dungeon_boss_reward_visible()

    def dungeon_close_finish(self) -> bool:
        """关闭完成弹窗（倒计时文案任意版本，固定位置绿 X）"""
        for _ in range(5):
            image = self.screenshot()
            if not self.dungeon_finish_visible(image):
                return True
            x, y = self.C_DUNGEON_FINISH_CLOSE.coord()
            self.device.click(x=x, y=y, control_name=self.C_DUNGEON_FINISH_CLOSE.name)
            self.device.click_record_clear()
            self.device.sleep(0.4)
        return not self.dungeon_finish_visible(self.screenshot())

    def dungeon_close_result_popups(self) -> bool:
        """
        关闭副本结算弹窗：完成弹窗在上，Boss 奖励弹窗可能同时叠在下面。

        只关完成弹窗会让奖励弹窗留在最上层挡住小地图，所以两个都要关；
        没有对应规则/弹窗时是 no-op。
        """
        finished = self.dungeon_close_finish()
        rewarded = self.dungeon_close_boss_reward()
        return finished and rewarded

    def dungeon_wait_auto_leave(self, dungeon_map: str, timeout: int = None) -> bool:
        """
        完成弹窗倒计时结束后游戏会自动传出副本，等地图名变化。

        只作为手动出口失败后的兜底，避免已完成的一局被当成失败。
        """
        timeout = timeout if timeout is not None else self.DUNGEON_AUTO_LEAVE_TIMEOUT
        timer = Timer(timeout).start()
        location = None
        while not timer.reached():
            self.device.stuck_record_clear()
            location = self.map_current_location()
            if location and not self.map_name_match(location[0], dungeon_map):
                logger.info(f'Auto left dungeon [{dungeon_map}], now {location}')
                self.ui_reset_current_page()
                return True
            self.device.sleep(1)
        logger.warning(f'Wait auto leave [{dungeon_map}] timeout, last {location}')
        return False

    def _dungeon_battle_stop(self) -> bool:
        """战斗停止条件：完成弹窗 / 目标丢失 / 目标换了 / 超时"""
        now = time.time()
        if now >= self._dungeon_fight_deadline:
            logger.info('Fight deadline reached')
            return True
        image = self.device.image if self.exist_image() else None
        if image is None:
            return False
        if self.dungeon_finish_visible(image):
            logger.info('Dungeon finish popup appeared while fighting')
            return True
        if self.dungeon_boss_reward_visible(image=image):
            logger.info('Boss reward popup appeared while fighting')
            return True
        # 完成/奖励弹窗优先，避免完成后的自动传出被误判成死亡
        if (self._dungeon_fight_map
                and now >= self._dungeon_next_map_check):
            self._dungeon_next_map_check = now + self.DUNGEON_MAP_CHECK_INTERVAL
            # 复用战斗循环本轮截图，避免地图检查再截一张图
            self.dungeon_check_in_map(self._dungeon_fight_map, image=image)
        if not self.ui_target_locked(image=image):
            logger.info('Target lost, stop attacking')
            return True
        if self.ui_target_action(image=image) != ACTION_ATTACK:
            logger.info('Target action changed, stop attacking')
            return True
        # 目标名 OCR 比模板判断重得多，每秒最多一次；开战时已由锁敌流程校验过名字。
        # 和锁敌用同一套白名单快路径（ui_target_name_rec），避免「水夹」这类 OCR 杂字
        # 在锁敌时被当成「水」、到战斗检查又被判成目标变化，来回切换卡死。
        if now >= self._dungeon_next_target_name_check:
            self._dungeon_next_target_name_check = (
                now + self.DUNGEON_TARGET_NAME_CHECK_INTERVAL)
            name = self.ui_target_name(names=self._dungeon_fight_target)
            if not name:
                # 右上角菜单可能挡住目标名，收起后重读一次
                name = self.ui_target_name(close_menu=True)
            if name and not any(self.ocr_name_match(name, expected)
                                for expected in self._dungeon_fight_target):
                logger.info(f'Target changed to [{name}], stop attacking')
                return True
        return False

    def dungeon_fight_boss(self, target_name, timeout: int = None,
                           map_name: str = None) -> str:
        """
        攻击指定 Boss 直到它被击杀或完成弹窗出现。

        规则：指定目标连续 5 次没锁到，判定目标已被击杀。
        目标名支持任务级别名，避免稀有字 OCR 误读导致误判。

        :return: 'killed' / 'finished' / 'timeout'
        """
        logger.hr(f'[{self.name}] 战斗目标 {target_name}')
        targets = self._dungeon_target_names(target_name)
        if len(targets) > 1:
            logger.attr('Target aliases', ', '.join(targets))
        timeout = timeout if timeout is not None else self.DUNGEON_FIGHT_TIMEOUT
        deadline = time.time() + timeout
        self._dungeon_fight_target = targets
        self._dungeon_fight_deadline = deadline
        self._dungeon_fight_map = map_name
        self._dungeon_next_map_check = time.time() + self.DUNGEON_MAP_CHECK_INTERVAL
        # 0 表示进入战斗后立即校验一次目标名，之后按间隔降频
        self._dungeon_next_target_name_check = 0.0
        include_attack = self.battle_use_normal_attack()
        while True:
            if self.dungeon_finish_detected():
                logger.info('Dungeon finish popup appeared, stop fighting')
                return 'finished'
            if self.dungeon_boss_reward_visible():
                logger.info(f'Boss reward popup appeared, [{target_name}] killed')
                self.dungeon_close_boss_reward()
                return 'killed'
            if time.time() >= deadline:
                logger.warning(f'Fight timeout for [{target_name}]')
                return 'timeout'
            if not self.ui_ensure_target_locked(
                    target_name=targets, action=ACTION_ATTACK,
                    max_switch=self.DUNGEON_FIGHT_LOCK_SWITCH, timeout=15):
                # 锁不到可能是死亡离场，先确认地图，再按击杀处理
                if self._dungeon_fight_map:
                    image = self.device.image if self.exist_image() else None
                    self.dungeon_check_in_map(self._dungeon_fight_map, image=image)
                logger.info(f'[{target_name}] not locked '
                            f'{self.DUNGEON_FIGHT_LOCK_SWITCH} times, assume killed')
                return 'killed'
            self.battle_queue_until(self._dungeon_battle_stop,
                                    include_attack=include_attack)

    def dungeon_read_rows(self) -> list:
        """OCR 当前屏幕的左侧列表，返回 [(副本名, 剩余次数, 行中心 y), ...]"""
        self.screenshot()
        roi = self.O_DUNGEON_LIST.roi
        items = []
        for item in self.O_DUNGEON_LIST.detect_and_ocr(self.device.image, logDisplay=False):
            if not item.ocr_text or not item.ocr_text.strip():
                continue
            ys = [point[1] for point in item.box]
            items.append((item.ocr_text, (min(ys) + max(ys)) / 2 + roi[1]))
        return parse_dungeon_rows(items, with_pos=True)

    def dungeon_read_list(self) -> list:
        """OCR 当前屏幕的左侧列表，返回 [(副本名, 剩余次数), ...]"""
        return [(name, count) for name, count, _ in self.dungeon_read_rows()]

    def dungeon_page_opened(self) -> bool:
        """
        当前是否已经停在「活动-副本」页（快速路径用）

        `dungeon_open_page()` 的整套流程（关活动弹窗 -> 回主页 -> 右上菜单 -> 活动 ->
        活动 tab -> 滑到副本子 tab）实测约 8s。重置前后的「读次数 / 选中行」如果当前页
        就能做完，就不用重开：2026-11-05 一次重置重开了 3 次副本页，白花约 26s。
        """
        self.screenshot()
        return self.appear(self.I_PAGE_ACTIVITY_DUNGEON)

    def dungeon_visible_count(self, name: str) -> int | None:
        """
        直接读当前副本页上某个副本的剩余次数

        页面没开、或这一行不在当前屏幕上时返回 None（交给调用方走完整扫描）。
        """
        if not self.dungeon_page_opened():
            return None
        for row_name, count, _ in self.dungeon_read_rows():
            if dungeon_name_matches(row_name, name):
                logger.info(f'Dungeon [{name}] count read on current screen: {count}')
                return count
        return None

    def dungeon_scan_counts(self, max_screens: int = None,
                           stop_name: str = None) -> dict:
        """
        识别副本页所有副本的剩余次数（列表可滚动，只 OCR 不点击）

        用“分段慢滑 + 相邻屏重叠”而不是一次快速滑到底：真机实测整段快滑
        （S_DUNGEON_LIST_SWIPE）一滑就跨了约 5 行，会跳过中间的副本（例如帝玉岭[多人]）。

        :param stop_name: 找到这个副本就提前结束（只读当前副本时用）
        :return: {副本名: 剩余次数}，包含列表里的全部副本
        """
        logger.hr(f'[{self.name}] 识别副本次数')
        if not self.dungeon_open_page():
            raise GameStuckError('Dungeon page does not appear')

        max_screens = max_screens if max_screens is not None else self.DUNGEON_SCAN_MAX_SCREENS
        counts = {}
        last_names = None
        for index in range(max_screens):
            rows = self.dungeon_read_list()
            logger.info(f'Dungeon list screen {index}: {rows}')
            for name, count in rows:
                if name in counts and counts[name] != count:
                    logger.warning(f'Dungeon [{name}] count changed '
                                   f'{counts[name]} -> {count}, keep first')
                    continue
                counts.setdefault(name, count)

            if stop_name and any(dungeon_name_matches(row_name, stop_name)
                                 for row_name, _ in rows):
                logger.info(f'Dungeon [{stop_name}] found, stop scanning')
                break

            names = tuple(name for name, _ in rows)
            if rows and names == last_names:
                logger.info('Dungeon list does not scroll any more')
                break
            last_names = names
            if index >= max_screens - 1:
                break

            self.ui_swipe_gentle(self.DUNGEON_SCROLL_START, self.DUNGEON_SCROLL_END,
                                 steps=3, step_delay=0.25)
            self.device.sleep(self.DUNGEON_SCROLL_SETTLE)

        logger.attr('Dungeon counts', counts)
        return counts

    def dungeon_config_counts(self) -> dict:
        """识别次数并换算成配置字段：{字段前缀: 剩余次数}（只含已接入配置的副本）"""
        return config_counts(self.dungeon_scan_counts())

    def dungeon_field_status(self, field: str) -> tuple:
        """
        只识别当前副本：打开副本页后逐屏 OCR，找到该行就提前结束。

        全程不点击左侧列表——列表行本身带剩余次数，不需要选中副本；
        选中只在重置时使用。条目所在屏不确定，所以找不到才往下滑。
        :return: (剩余次数 | None, 特权剩余次数 | None)
        """
        name = FIELD_NAMES.get(field, field)
        # 快速路径：重置刚提交完时人还停在副本页，那一行就在当前屏上，直接读
        # （省掉一次 ~8s 的「关掉活动弹窗再重开 + 逐屏下滑」）
        count = self.dungeon_visible_count(name)
        if count is None:
            counts = self.dungeon_scan_counts(stop_name=name)
            count = counts.get(name)
        privilege = self.dungeon_privilege_count()
        if count is None:
            logger.warning(f'Unable to read remaining count for [{name}], counts={counts}')
        return count, privilege

    def dungeon_privilege_count(self) -> int | None:
        """识别底部「特权额外挑战剩余次数」"""
        self.screenshot()
        results = self.O_DUNGEON_PRIVILEGE_COUNT.detect_and_ocr(
            self.device.image, logDisplay=False)
        text = ''.join(item.ocr_text for item in results)
        count = parse_privilege_count(text)
        logger.attr('Dungeon privilege count', f'{text} -> {count}')
        return count

    def dungeon_status(self) -> dict:
        """
        读取当前副本状态快照

        :return: {'counts': {配置字段: 剩余正常次数}, 'privilege': 特权剩余次数}
        """
        counts = self.dungeon_config_counts()
        privilege = self.dungeon_privilege_count()
        return {'counts': counts, 'privilege': privilege}

    def privilege_dungeon_field(self) -> str | None:
        """
        取配置里的特权副本字段（只接受已勾选且次数=2 的副本）

        配置下拉框已经按这两个条件过滤；这里再校验一次，防止旧配置/手改 json 不合法。
        """
        cfg = self.config.dungeon.dungeon_config
        field = getattr(cfg.privilege_dungeon, 'value', cfg.privilege_dungeon)
        if not field or field == 'none':
            return None
        if not getattr(cfg, f'{field}_enable', False):
            logger.warning(f'Privilege dungeon [{field}] is not enabled, ignore')
            return None
        if getattr(cfg, f'{field}_count', 0) != 2:
            logger.warning(f'Privilege dungeon [{field}] count is not 2, ignore')
            return None
        return field

    def dungeon_click_reset(self) -> bool:
        """
        点击右侧固定位置的「重置」按钮，并处理它的二次确认弹窗。

        重置的作用：打 2 次及以上的副本跑完一次后，列表次数可能还没减 1，
        不重置怪物也不会刷新；点击后次数才会减 1 并刷新怪物。
        调用方负责重新识别次数确认是否生效。

        **确认弹窗必须点掉**：它是模态框，不点确定/取消的话，之后关活动页、切子 tab、
        点绿X 全被吞掉，最后只能干等 ui_goto 60s 超时 + GameStuck 重启游戏
        （2026-11-05 02:59 就是这样挂的，白搭当天整个人副本轮次）。
        """
        self.screenshot()
        if not self.dungeon_detail_ready():
            logger.warning('Dungeon detail is not ready, cannot click reset')
            return False
        logger.hr(f'[{self.name}] 重置当前副本')
        self.appear_then_click(self.I_DUNGEON_RESET_BUTTON)
        self.device.click_record_clear()
        self.device.sleep(0.5)
        return self.dungeon_confirm_reset()

    # 重置相关文案：用 detect_and_ocr 取文本再精确比对，**不要**用 RuleOcr 的 keyword ——
    # keyword 在整串匹配不到时会退化成「逐字匹配」（base_ocr.filter），
    # 「重置成功」「无法重置」「真的要重置」会互相被认成对方（实测「无弹窗」页面上
    # kw=重置成功 也命中，命中的是「重置」按钮）。
    RESET_DIALOG_TEXT = '真的要重置'
    RESET_SUCCESS_TEXT = '重置成功'
    RESET_FAILED_TEXT = '无法重置'
    # 等确认框 / 结果浮层的上限（秒）；真机实测点完重置 ~0.3s 就弹出来
    DUNGEON_RESET_CONFIRM_TIMEOUT = 6

    def dungeon_ocr_text(self, rule) -> str:
        """OCR 一块区域并把文本拼成一行（判弹窗/浮层文案用，不额外截图）"""
        if getattr(self.device, 'image', None) is None:
            return ''
        return ''.join(item.ocr_text
                       for item in rule.detect_and_ocr(self.device.image, logDisplay=False))

    def dungeon_confirm_reset(self, timeout: float = None) -> bool:
        """
        处理点「重置」之后的两件事：

        1. 模态确认框「真的要重置么？（…副本的进入次数将减1…）」-> 点「确定」；
        2. 结果浮层「重置成功」/「无法重置」-> 判成败并关掉浮层。

        确认框是**模态**的：不点掉，之后关活动页、切子 tab、点绿X 全被吞掉，
        最后只能干等 ui_goto 60s 超时 + GameStuck 重启游戏
        （2026-11-05 02:59 就是这样挂的，白搭当天整个人副本轮次）。

        「无法重置」是浮层不是模态框，但同样是明确失败信号：不能当成功继续往下跑，
        否则次数没变，后面只会重复重置、最后抛 RuntimeError。

        :param timeout: 等确认框/结果浮层的上限（秒）
        :return: True = 重置已提交（或本来就不需要确认）；
                 False = 没法确认（弹窗点不掉 / 游戏提示「无法重置」），调用方按失败处理
        """
        timeout = self.DUNGEON_RESET_CONFIRM_TIMEOUT if timeout is None else float(timeout)
        timer = Timer(timeout).start()
        clean = 0
        while not timer.reached():
            self.screenshot()
            # 先看结果浮层（识别块更小更快）：命中就是确定结论
            result = self.dungeon_ocr_text(self.O_DUNGEON_RESET_RESULT)
            if self.RESET_FAILED_TEXT in result:
                logger.warning('重置失败：游戏提示「无法重置」（次数不足或已重置过）')
                self.dungeon_close_reset_prompt()
                return False
            if self.RESET_SUCCESS_TEXT in result:
                logger.info('重置成功')
                self.dungeon_close_reset_prompt()
                return True
            if self.RESET_DIALOG_TEXT in self.dungeon_ocr_text(self.O_DUNGEON_RESET_DIALOG):
                clean = 0
                logger.info('点「确定」确认重置')
                self.click(self.C_DUNGEON_RESET_CONFIRM)
                self.device.click_record_clear()
                self.device.sleep(0.5)
                continue
            # 既没有确认框也没有结果浮层：连续两帧都干净才认为「重置直接生效了」
            clean += 1
            if clean >= 2:
                return True
            self.device.sleep(0.3)
        logger.warning('重置确认框没点掉（模态框会吃掉之后所有点击），本次重置按失败处理')
        return False

    def dungeon_close_reset_prompt(self) -> None:
        """点浮层右上角绿X关掉「重置成功/无法重置」：它盖住副本列表，会干扰后面读次数"""
        for _ in range(3):
            self.screenshot()
            text = self.dungeon_ocr_text(self.O_DUNGEON_RESET_RESULT)
            if self.RESET_SUCCESS_TEXT not in text and self.RESET_FAILED_TEXT not in text:
                return
            self.click(self.C_DUNGEON_RESET_PROMPT_CLOSE)
            self.device.click_record_clear()
            self.device.sleep(0.4)

    # ---------------------------------------------------------------- 选中与切换
    def dungeon_feature_rules(self) -> list:
        """右侧选中特征：[(RuleImage, 副本名), ...]"""
        return [
            (self.I_SHAYU_MULTI_FEATURE, '沙狱[多人]'),
            (self.I_SHAYU_SOLO_FEATURE, '沙狱[单人]'),
            (self.I_DIYULING_MULTI_FEATURE, '帝玉岭[多人]'),
            (self.I_DIYULING_SOLO_FEATURE, '帝玉岭[单人]'),
            (self.I_LIULI_FEATURE, '琉璃幻境'),
            (self.I_XIANJU_FEATURE, '仙居福地'),
            (self.I_TIANYUAN_FEATURE, '天渊灵岛'),
            (self.I_ZHIZUN_FEATURE, '至尊巅峰'),
        ]

    def dungeon_feature_scores(self, image=None) -> list:
        """右侧特征匹配分数，按高到低返回 [(score, 副本名), ...]"""
        if image is None:
            self.screenshot()
            image = self.device.image
        scores = []
        for rule, name in self.dungeon_feature_rules():
            if rule.image is None or rule.image.size == 0:
                continue
            source = rule.corp(image)
            if source is None or source.size == 0:
                continue
            if (rule.image.shape[0] > source.shape[0]
                    or rule.image.shape[1] > source.shape[1]):
                continue
            score = float(cv2.matchTemplate(source, rule.image,
                                            cv2.TM_CCOEFF_NORMED).max())
            scores.append((score, name))
        scores.sort(reverse=True)
        return scores

    def dungeon_selected_name(self, image=None) -> str | None:
        """当前右侧选中的副本名（特征匹配），无法确定时返回 None"""
        scores = self.dungeon_feature_scores(image)
        if not scores:
            return None
        best_score, best_name = scores[0]
        second_score = scores[1][0] if len(scores) > 1 else 0.0
        logger.attr('Dungeon selected feature',
                    f'{best_name} {best_score:.3f} second {second_score:.3f}')
        if (best_score < self.DUNGEON_FEATURE_MIN_SCORE
                or best_score - second_score < self.DUNGEON_FEATURE_MIN_MARGIN):
            return None
        return best_name

    def dungeon_detail_ready(self, image=None) -> bool:
        """
        右侧详情是否已刷新：重置按钮位置固定，每一行选中后都会出现，
        用它当“详情已加载”的标志。
        """
        if image is None:
            self.screenshot()
            image = self.device.image
        return self.I_DUNGEON_RESET_BUTTON.match(image)

    def dungeon_selected_row_center(self, image=None) -> int | None:
        """左侧列表当前选中行的中心 y（黄色描边）；识别不到返回 None"""
        if image is None:
            self.screenshot()
            image = self.device.image
        x, y, w, h = self.O_DUNGEON_LIST.roi
        roi = image[y:y + h, x:x + w].astype(int)
        red, green, blue = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
        mask = ((red > 120) & (green > 90) & (blue < 90)
                & ((red - blue) > 60))
        ys = np.nonzero(mask)[0]
        # 选中框是两条长横线；按行统计，排除小图标里的零散黄色
        per_row = np.bincount(ys, minlength=h)
        border_rows = np.nonzero(per_row >= self.DUNGEON_SELECTED_MIN_ROW_PIXELS)[0]
        if len(border_rows) < 2:
            return None
        return int((border_rows.min() + border_rows.max()) / 2 + y)

    def dungeon_row_selected(self, name: str, fallback_y: int) -> bool:
        """点击行后确认选中：黄色选中框对齐目标行；识别不到再回退到右侧特征"""
        image = self.screenshot()
        selected_y = self.dungeon_selected_row_center(image)
        if selected_y is not None:
            rows = self.dungeon_read_rows()
            target_y = next((row_y for row_name, _, row_y in rows
                             if dungeon_name_matches(row_name, name)), None)
            if target_y is not None:
                logger.attr('Dungeon selected row', f'{selected_y} vs {target_y}')
                return abs(selected_y - target_y) <= self.DUNGEON_SELECTED_ROW_TOLERANCE
            if abs(selected_y - fallback_y) <= self.DUNGEON_SELECTED_ROW_TOLERANCE:
                return True
        selected = self.dungeon_selected_name(image)
        if selected and dungeon_name_matches(selected, name):
            logger.info(f'Dungeon [{name}] selected (feature verified)')
            return True
        return False

    def dungeon_click_row(self, name: str, rows: list = None) -> bool:
        """
        在当前屏的副本列表里找到目标行并点选

        只读不滚（滚动由调用方决定），行不在当前屏 / 点击确认不了都返回 False。

        :param rows: 已经读好的列表（不传就现读一次）
        :return: 是否已选中
        """
        rows = self.dungeon_read_rows() if rows is None else rows
        logger.info(f'Dungeon rows: {rows}')
        target = next(((row_name, row_y) for row_name, _, row_y in rows
                       if dungeon_name_matches(row_name, name)), None)
        if target is None:
            return False
        for attempt in range(2):
            logger.info(f'Click dungeon row [{target[0]}] at '
                        f'({self.DUNGEON_ROW_X}, {target[1]})')
            self.device.click(x=self.DUNGEON_ROW_X, y=target[1],
                              control_name='dungeon_row')
            self.device.click_record_clear()
            self.device.sleep(self.DUNGEON_CLICK_SETTLE)
            if self.dungeon_row_selected(name, target[1]):
                logger.info(f'Dungeon [{name}] selected')
                return True
            logger.warning(f'Dungeon [{name}] row click not verified, '
                           f'retry {attempt + 1}/2')
            rows = self.dungeon_read_rows()
            target = next(((row_name, row_y) for row_name, _, row_y in rows
                           if dungeon_name_matches(row_name, name)), None)
            if target is None:
                return False
        return False

    def dungeon_select(self, name: str, max_scrolls: int = None) -> bool:
        """
        点击左侧列表选中指定副本（只在重置前调用）。

        按 OCR 找到目标行的实际 y 再点击（列表滚动/回弹后行位置会变，不能用
        固定坐标）；点击后优先用左侧黄色选中框确认，其次才用右侧特征兜底。
        找不到目标行或确认不了就返回 False，不再逐行乱点。

        快速路径：重置流程里刚读完次数、人还停在副本页，目标行通常就在当前屏上，
        直接点即可 —— 省掉一次「关掉活动弹窗再重开」（约 8s，重开只是为了把列表
        滚回顶部，见 dungeon_open_page 的说明）。读不到才走完整流程。
        """
        logger.hr(f'[{self.name}] 选中副本 -> {name}')
        if self.dungeon_page_opened():
            if self.dungeon_click_row(name):
                return True
            logger.info(f'Dungeon [{name}] not on current screen, reopen the page')

        if not self.dungeon_open_page():
            raise GameStuckError('Dungeon page does not appear')

        max_scrolls = max_scrolls if max_scrolls is not None else self.DUNGEON_SCAN_MAX_SCREENS
        for index in range(max_scrolls):
            if self.dungeon_click_row(name):
                return True
            if index >= max_scrolls - 1:
                break
            self.ui_swipe_gentle(self.DUNGEON_SCROLL_START, self.DUNGEON_SCROLL_END,
                                 steps=3, step_delay=0.25)
            self.device.sleep(self.DUNGEON_SCROLL_SETTLE)

        logger.warning(f'Dungeon [{name}] not found in list')
        return False

    # ---------------------------------------------------------------- 通用能力
    def prepare(self, timeout: int = 60) -> None:
        """确保游戏在线并停留在主页面（不在主页面先回，回不去则重启游戏）"""
        logger.hr(f'[{self.name}] 准备主页面')
        if not self.device.app_is_running():
            logger.info('游戏未运行，重启游戏')
            self.ui_restart_game()
            return
        self.ui_reset_current_page()
        try:
            if self.ui_goto(page_main, timeout=timeout):
                # 关掉会盖住入口的主页面弹窗（活动弹窗等）
                self.map_close_main_popup()
                return
            logger.warning('无法切回主页面，重启游戏')
        except (GameNotRunningError, GamePageUnknownError) as e:
            logger.warning(f'当前页面异常（{e}），重启游戏')
        self.ui_restart_game()

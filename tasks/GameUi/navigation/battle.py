# This Python file uses the following encoding: utf-8
"""
战斗能力（SimpleBattle）：目标锁定 + 所有战斗执行能力

**战斗执行（点技能/冷却/识别/按预设攻击）已经搬到 `tasks/Battle/attack.py`**，
这里只保留「目标锁定」这类纯 UI 操作（依赖 GameUi 的 OCR/点击素材），
然后把 `BattleAttack` 混进来，任务直接调用 `battle_skill_loop()` 等队列模式入口。

- 目标锁定：`ui_lock_target()` 点右侧竖排「目标」按钮、`ui_target_name()` 读锁定目标名
- 锁定目标把关（通用）：
  - `ui_target_locked()` 是否已锁定任意目标（血条框雕花模板匹配）
  - `ui_target_action()` 右下角动作按钮：attack / gather / interact / other（盘面色）
  - `ui_target_attackable()` 动作按钮是否为「攻击」
  - `ui_ensure_target_locked(target_name=...)` 收起菜单 -> 锁目标 -> 校验按钮/名称，
    不符合就点「目标」切换，直到满足或超时（场景 1 单目标 / 场景 2 多目标指定名称）
- 战斗执行（见 tasks/Battle/attack.py）：
  - 单次点击：`battle_click_once / battle_click_attack / battle_click_skill`（7 个技能位）
  - 技能冷却：`battle_skill_state()`（ready / cooling / unknown，防抖后，调试用）、
    `battle_states_raw()`（战斗循环用的原始状态）、
    `battle_log_skill_states()`（校准用，一行打印 7 个位的状态与分数）
  - 技能位识别：`battle_slot_skills()` / `battle_log_slot_skills()`
  - 释放计划：`battle_plan()`（识别 + 预设优先级 + 禁用 -> 点击顺序）、
    `battle_plan_slots()`（只要技能位下标，节奏模式用）
  - **唯一战斗模式（节奏式）**：`battle_skill_loop(slots, check_stop=..., target_check=...)`
    每轮一张截图 -> 停止/目标/7 位冷却 -> 点优先级最高且冷却好的技能 -> 等 `skill_interval`，
    不阻塞等冷却确认、不重试；简写入口 `battle_queue_until(stop_check)`

目标锁定是主页面通用能力：「目标」按钮在右侧竖排
（要收起右上角菜单 `ui_close_menu` 后才露出），
WorldBoss 与域外迷窟都用它，素材与规则统一放在 GameUi 里，任务只调方法。
"""
import time
from typing import Callable

from module.atom.ocr import RuleOcr
from module.base.timer import Timer
from module.logger import logger
from tasks.Battle.attack import BattleAttack
from tasks.Battle.target_action import (ACTION_ATTACK, ACTION_NAMES_ZH,
                                        classify_action_button, is_attackable)
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.core.ocr import OcrHelpers
from tasks.base_task import BaseTask


def _log_target_name(task, text: str) -> None:
    """同一目标会被反复 OCR，只在名字变化时写 INFO，其余留 DEBUG"""
    if not text:
        return
    if getattr(task, '_target_name_logged', None) != text:
        logger.attr('Target name', text)
        task._target_name_logged = text
    else:
        logger.debug('[Target name] %s', text)


class SimpleBattle(BattleAttack, BaseTask, GameUiAssets):
    # 目标名识别：灰度放大倍数与置信度下限（彩色描边字要整行放大才读得出来）
    TARGET_NAME_SCALES = (2, 3)
    TARGET_NAME_SCORE = 0.5
    # 目标名读取优先 rec-only 快路径（给了白名单时），失败再走原图直接检测。
    # 真机实测直接识别更准；要跳过直接检测把它设 False。
    TARGET_NAME_DIRECT = True

    # 目标名字体颜色过滤：红字是可攻击目标，白字是不可攻击目标。
    # 截图是 RGB；HSV 的 H 为 0-179，红色跨 0 度，所以拆成两段；白色用低饱和高亮。
    TARGET_NAME_COLOR_FILTER = {
        'method': 'HSV',
        'ranges': (
            ((0, 80, 80), (12, 255, 255)),
            ((168, 80, 80), (180, 255, 255)),
            ((0, 0, 170), (180, 45, 255)),
        ),
        'binary': True,
    }
    # 已知目标名时的快速路径：颜色掩膜后只做单行识别，不跑检测模型。
    # 真机两张图实测 10~13ms，而 detect_and_ocr 约 270ms。
    TARGET_NAME_REC_MIN_SCORE = 0.8
    TARGET_NAME_REC_MAX_LEN = 12
    # 与 O_TARGET_NAME 同 ROI 的颜色过滤版；业务规则不直接改生成出来的 assets.py。
    O_TARGET_NAME_COLOR = RuleOcr(
        roi=tuple(GameUiAssets.O_TARGET_NAME.roi),
        area=tuple(GameUiAssets.O_TARGET_NAME.area),
        mode="Full", method="Default", keyword="",
        name="target_name_color", color_filter=TARGET_NAME_COLOR_FILTER,
    )

    # 锁定目标的切换节奏：每次点完「目标」停一下，等界面刷新
    TARGET_LOCK_SWITCH_INTERVAL = 0.5
    # 最多点几次「目标」按钮，超了就放弃
    TARGET_LOCK_MAX_SWITCH = 10
    # 锁定目标的整体超时（秒）
    TARGET_LOCK_TIMEOUT = 30
    # 目标丢失补锁：连续切不到目标时，多久检查一次打怪点位置（秒）
    RELOCK_POSITION_CHECK_SECONDS = 60

    def ui_target_name(self, scales: tuple = None, min_score: float = None,
                       close_menu: bool = False, names: list = None) -> str:
        """
        读取当前锁定目标的名称，读不到返回空串

        两条路，按顺序尝试：

        0. `ui_target_name_rec()`：已知目标名白名单时，颜色掩膜后只做单行识别（最快，约 10ms）；
        1. `ui_target_name_direct()`：原图里直接检测文字框再拼串。

        2026-11-05 真机 11 帧对照（帝玉岭/沙狱）：直接识别 11/11 全对。
        颜色过滤只用于快路径的掩膜；不再走彩色检测/灰度兜底，避免一次失败多花约 270ms。

        :param scales: 兼容旧调用，当前未使用
        :param min_score: 兼容旧调用，当前未使用
        :param close_menu: True 时先收起右上角菜单，避免菜单遮挡目标名；
                           默认 False，由调用方保证菜单状态
        :param names: 已知目标名白名单；给出时才启用最快的 rec-only 路径
        """
        if close_menu:
            self.ui_close_menu()
        if names:
            fast = self.ui_target_name_rec(names)
            if fast:
                return fast
        if self.TARGET_NAME_DIRECT:
            return self.ui_target_name_direct()
        return ''

    def ui_target_name_rec(self, names: list = None) -> str:
        """
        已知目标名白名单时的快速读取：颜色掩膜 -> 只做单行识别（不跑 det）

        和 detect_and_ocr 的区别：ROI 固定、只有一行目标名，检测模型是纯开销；
        rec-only 在真机两张图上都是对的，耗时约 10ms（detect 约 270ms）。
        结果必须能在白名单里匹配上才采用，否则返回空串交给完整路径，
        避免把背景误读成名字。

        :param names: 目标名白名单
        :return: 匹配到的规范名称，未匹配返回空串
        """
        if not names:
            return ''
        image = self.device.image if self.exist_image() else None
        if image is None:
            return ''
        rule = getattr(self, 'O_TARGET_NAME_COLOR', None)
        if rule is None:
            rule = getattr(self, 'O_TARGET_NAME', None)
        if rule is None:
            return ''
        roi = tuple(int(v) for v in getattr(rule, 'roi', ()))
        if len(roi) != 4:
            return ''
        crop = rule.crop(image, roi)
        if crop is None or getattr(crop, 'size', 0) == 0:
            return ''
        try:
            text, score = rule.model.ocr_single_line(rule.pre_process(crop))
        except Exception as e:
            logger.debug(f'Fast target name OCR failed: {e}')
            return ''
        text = str(text).strip() if text is not None else ''
        score = float(score) if score is not None else 0.0
        if score != score:  # nan
            score = 0.0
        min_score = float(getattr(self, 'TARGET_NAME_REC_MIN_SCORE', 0.8))
        max_len = int(getattr(self, 'TARGET_NAME_REC_MAX_LEN', 12))
        if not text or len(text) > max_len or score < min_score:
            logger.debug(f'Fast target name skipped: [{text}] ({score:.2f})')
            return ''
        matched = OcrHelpers.ocr_name_pick(text, names)
        if matched:
            _log_target_name(self, matched)
            return matched
        logger.debug(f'Fast target name miss: [{text}] ({score:.2f})')
        return ''

    def ui_target_name_direct(self) -> str:
        """
        原图 ROI 里直接检测文字框并拼串（不缩放、不转灰度）

        和 `ocr_color_name` 的区别：那个是「整块 ROI 缩放 -> 整行识别」，会把 ROI 里
        的怪物身体、血条一起喂给模型；这里先检测出文字框、只认框里的字，且不插值，
        小字号的细笔画（王/主/玉）不容易被糊掉。

        :return: 识别到的文字，读不到返回空串
        """
        image = self.device.image if self.exist_image() else None
        if image is None:
            return ''
        text = ''.join(item.ocr_text for item in
                       self.O_TARGET_NAME.detect_and_ocr(image, logDisplay=False))
        _log_target_name(self, text)
        return text

    def ui_lock_target(self, interval: float = None) -> bool:
        """
        点右侧竖排的「目标」按钮，锁定/切换到下一个目标

        必须先收起右上角菜单（ui_close_menu），否则「目标」那一列被菜单图标盖住。

        :param interval: 点击间隔（限频）
        :return: 点到了返回 True
        """
        self.screenshot()
        # 点图标下方的「目标」文字比点图标稳（图标区域小，识别容易抖）
        return self.appear_then_click(self.I_TARGET_BUTTON,
                                      action=self.C_TARGET_BUTTON_CLICK,
                                      interval=interval, log=False)

    # ---------------------------------------------------------------- 快速补锁
    # 目标死后快速补锁：点「目标」后等界面刷新的时间（秒）。
    # 通用流程是 TARGET_LOCK_SWITCH_INTERVAL=0.5s，实测迷窟里换目标几乎即时，0.15s 够。
    RELOCK_SETTLE = 0.15
    # 补锁最多切几次目标（切到可攻击 / 白名单里的活怪为止；第一下常锁到刚死的地尸）
    RELOCK_MAX_SWITCH = 3

    def battle_relock_target(self, names=None, max_switch: int = None,
                             abort_check: Callable[[], bool] = None) -> bool:
        """
        目标死后快速补锁（连续刷怪场景专用）

        为什么不复用 `ui_ensure_target_locked`：它一次约 1.1s，而开销几乎不在 OCR 上
        —— 目标名 OCR 实测只有 ~20ms，大头是 `ui_close_menu`、0.5s 的换目标间隔
        和每次判定各截一次图。这里直接点固定坐标的「目标」按钮（战斗中它一直在），
        换目标只等 RELOCK_SETTLE。

        每切一次都判「已锁定 + 动作按钮是攻击」，并按需校验名字：
        同一坐标周围可能路过玩家，只看「能攻击」会打错人。

        :param names: 目标名白名单（None / 空 = 不校验名字）
        :param max_switch: 最多切几次（默认 RELOCK_MAX_SWITCH）。
                           「刷完这一波就没了」的场景（不周山一层 4~5 只）传 1：
                           有怪一次就补上，没怪就立刻交回外层，别空切
        :param abort_check: 中途放弃的检查（无参），返回 True 立刻收工返回 False。
                            用于死亡复活/掉线后置位重走：别在复活点原地空切目标
        :return: True = 已锁到可打的目标；False = 没锁到，交给调用方走完整流程
        """
        switches = self.RELOCK_MAX_SWITCH if max_switch is None else max(1, int(max_switch))
        for _ in range(switches):
            if abort_check is not None and abort_check():
                logger.info('补锁被中断，交回外层')
                return False
            x, y = self.C_TARGET_BUTTON_CLICK.coord()
            # 高频补锁点击不写 INFO，避免刷屏
            self.device.click(x=x, y=y, control_name='BATTLE_TARGET', log=False)
            self.device.click_record_clear()
            self.device.sleep(self.RELOCK_SETTLE)
            image = self.screenshot()
            if not self.ui_target_attackable(image=image):
                continue
            if not names:
                return True
            name = self.ui_target_name(names=names)
            if name and any(self.ocr_name_match(name, expected) for expected in names):
                return True
            # 只保留「指定了白名单但锁到别的目标」这条关键信息
            logger.info(f'补锁到 [{name or "?"}]，不在白名单 {list(names)}，继续切')
        logger.debug('快速补锁没锁到目标，交回完整流程')
        return False

    def battle_switch_target_once(self) -> bool:
        """
        点一次「目标」按钮切换目标（不等待、不截图、不校验）

        给「丢失后只切一次、下一轮截图再判」的节奏式流程用（野外雪人）：
        补锁的校验交给下一轮 `target_check`，省掉补锁内部的一次截图和一轮识别。
        """
        x, y = self.C_TARGET_BUTTON_CLICK.coord()
        self.device.click(x=x, y=y, control_name='BATTLE_TARGET', log=False)
        self.device.click_record_clear()
        return True

    def battle_target_ok(self, names=None, image=None) -> bool:
        """
        放技能前确认「锁着的就是白名单目标」，避免打到路过的玩家

        每次现查名字（不缓存）：玩家可攻击，只判「可攻击」会在怪死后 /
        游戏自动转锁到玩家时继续打偏。名字读不出来时按原目标处理；
        白名单为空 = 不校验名字。校验通过时清零补锁失败计数。
        """
        if not self.ui_target_attackable(image=image):
            return False
        if names:
            name = self.ui_target_name(names=names)
            if name and not any(self.ocr_name_match(name, expected) for expected in names):
                logger.warning(f'锁着的目标变成 [{name}]，不在白名单 {names}，停止放技能')
                return False
        self._target_fail_count = 0
        return True

    def battle_relock_abort(self) -> bool:
        """目标丢失补锁是否应中止（死亡/掉线/回位中）；任务按需覆盖"""
        return False

    def battle_relock_recover_position(self) -> bool:
        """连续切不到目标时回打怪点；返回 False 表示回不去；任务按需覆盖"""
        return True

    def battle_relock_once(self) -> bool:
        """
        目标丢失：点一次「目标」按钮切换，然后立刻回战斗循环的截图开头

        补锁内部不等待、不截图、不校验，把「是不是可攻击 + 名字对不对」
        留给下一轮 `battle_target_ok`。菜单展开时目标按钮会被盖住，先收起菜单，
        本轮不点目标。

        无目标时会连续点很多次，位置检查按 `RELOCK_POSITION_CHECK_SECONDS`
        节流：每 60s 调一次 `battle_relock_recover_position`。
        """
        if self.battle_relock_abort():
            return False
        if self.menu_icons_visible():
            self.ui_close_menu(abort_check=self.battle_relock_abort)
            return True
        self.battle_switch_target_once()
        self._target_fail_count = getattr(self, '_target_fail_count', 0) + 1
        now = time.time()
        if now >= getattr(self, '_next_relock_position_check', 0.0):
            self._next_relock_position_check = now + self.RELOCK_POSITION_CHECK_SECONDS
            logger.warning(f'连续 {self._target_fail_count} 次没有切到白名单目标，'
                           f'检查打怪点位置')
            if not self.battle_relock_recover_position():
                return False
        return True

    def battle_on_target_lost(self, names=None, abort_check: Callable[[], bool] = None):
        """
        生成 `battle_skill_loop(on_target_lost=...)` 的回调

        按任务「战斗配置」里的 `fast_relock` 决定：
        - 开：目标丢了就原地补锁，返回 True 继续打（连续刷怪、限时多杀）；
        - 关：返回 False，循环按原逻辑结束（单 boss / 刷怪间隔长，等刷新更划算）。

        `abort_check` 返回 True 时（死亡复活/掉线要重走）直接返回 False，
        不在复活点原地补锁，交回外层走位。
        """
        def _relock() -> bool:
            if abort_check is not None and abort_check():
                return False
            if not self.battle_fast_relock():
                return False
            return self.battle_relock_target(names, abort_check=abort_check)
        return _relock

    # ---------------------------------------------------------------- 锁定目标把关
    def ui_target_locked(self, image=None) -> bool:
        """
        当前是否锁定了任意目标（血条框右侧雕花做模板匹配）

        :param image: 不传就用当前截图（没有就现截）
        """
        image = self._battle_image(image)
        if image is None:
            return False
        return self.I_TARGET_LOCKED.match(image)

    def ui_target_action(self, image=None) -> str | None:
        """
        右下角动作按钮的类别：attack / gather / interact / other

        红盘「攻击」= 可攻击；绿盘「采集」/ 蓝盘「交互」= 不可攻击。
        按钮不可见（菜单/弹窗里）返回 None。

        :param image: 不传就用当前截图（没有就现截）
        """
        return classify_action_button(self._battle_image(image))

    def ui_target_attackable(self, image=None) -> bool:
        """
        当前是否锁定了一个可攻击目标（已锁定 且 动作按钮为「攻击」）

        注意：没锁目标时按钮也可能是红色「攻击」，必须两件事一起判断。
        """
        image = self._battle_image(image)
        return (self.ui_target_locked(image=image)
                and is_attackable(self.ui_target_action(image=image)))

    @staticmethod
    def _target_name_list(target_name) -> list:
        """把配置里的目标名（str / 逗号分隔 / list）规整成非空名称列表"""
        if not target_name:
            return []
        if isinstance(target_name, str):
            target_name = target_name.split(',')
        return [str(name).strip() for name in target_name if str(name).strip()]

    def ui_ensure_target_locked(self, target_name=None, action: str = ACTION_ATTACK,
                                max_switch: int = None, timeout: float = None,
                                name_scales: tuple = None, name_score: float = None,
                                close_menu: bool = True,
                                abort_check: Callable[[], bool] = None) -> bool:
        """
        锁定目标并把关：确保「已锁定 + 动作按钮符合 +（可选）目标名匹配」

        流程：收起右上角菜单 -> 截图判断是否已锁定；不满足条件就点「目标」按钮
        切换到下一个目标，直到满足或切换次数/超时用尽。

        两种场景：
        1. 地图里只有一个可锁定目标：`ui_ensure_target_locked()`，
           只要求锁到目标且按钮是「攻击」，不校验名称；
        2. 一个地方有多个目标、指定了名称：`ui_ensure_target_locked(target_name='妖化蟹将')`，
           先确认按钮是「攻击」，再 OCR 目标名，对不上就继续切目标。

        调用方负责先把角色移动到目标附近；本方法只做锁定与校验。

        :param target_name: 指定目标名（str / 逗号分隔 / list），None = 不校验名称
        :param action: 期望的动作，默认 attack（可攻击）；None = 不限制动作
        :param max_switch: 最多点几次「目标」按钮（默认 TARGET_LOCK_MAX_SWITCH）
        :param timeout: 超时时间（秒，默认 TARGET_LOCK_TIMEOUT）
        :param name_scales: 目标名 OCR 放大倍数（默认 TARGET_NAME_SCALES）
        :param name_score: 目标名 OCR 置信度下限（默认 TARGET_NAME_SCORE）
        :param close_menu: 是否先收起右上角菜单（「目标」按钮会被菜单盖住）
        :param abort_check: 中途放弃的检查（无参），返回 True 立刻收工返回 False。
                            用于「等锁目标的时候外面弹了结算/提示」：弹窗把背景压暗后
                            菜单特征也匹配不上，不收工会一路空转到超时（实测白等 6s）。
                            **实现里每轮都会调一次，所以它不能截图**，只看最新一帧
        :return: 锁定成功 True
        """
        names = self._target_name_list(target_name)
        max_switch = self.TARGET_LOCK_MAX_SWITCH if max_switch is None else int(max_switch)
        timeout = self.TARGET_LOCK_TIMEOUT if timeout is None else float(timeout)
        need_text = ACTION_NAMES_ZH.get(action, action) if action else ''

        logger.hr('Lock target', level=2)
        if close_menu:
            self.ui_close_menu(abort_check=abort_check)

        timer = Timer(timeout).start()
        switches = 0
        while True:
            if abort_check is not None and abort_check():
                logger.info('Abort target lock')
                return False
            # 长时间轮询，清掉卡死/连点记录，避免被框架判成卡死
            self.device.stuck_record_clear()
            self.device.click_record_clear()
            self.screenshot()
            image = self.device.image

            if self.ui_target_locked(image=image):
                current = self.ui_target_action(image=image)
                # action=None 表示只要求锁定，不限制按钮动作
                if action is None or current == action:
                    if not names:
                        logger.info('Target locked' if action is None
                                    else f'Target locked, action is {need_text}')
                        return True
                    name = self.ui_target_name(scales=name_scales, min_score=name_score, names=names)
                    if any(OcrHelpers.ocr_name_match(name, expected) for expected in names):
                        logger.debug(f'Target locked and matched: {name}')
                        return True
                    # 指定了白名单时只打印「锁到的不是目标名」，匹配成功不刷屏
                    logger.info(f'Target [{name or "?"}] not in {names}, switch target')
                else:
                    logger.info(f'Target action is {ACTION_NAMES_ZH.get(current, current)}, '
                                f'need {need_text}, switch target')
            else:
                logger.debug('No target locked, click target button')

            if switches >= max_switch:
                logger.warning(f'Target lock failed after {max_switch} switches')
                return False
            if timer.reached():
                logger.warning(f'Target lock timeout after {timeout}s')
                return False

            switches += 1
            # 用当前这张截图点按钮，不重复截图；间隔靠 sleep 保证
            self.appear_then_click(self.I_TARGET_BUTTON,
                                   action=self.C_TARGET_BUTTON_CLICK,
                                   log=False)
            self.device.sleep(self.TARGET_LOCK_SWITCH_INTERVAL)

    def ui_target_lost_check(self, action: str = ACTION_ATTACK):
        """
        生成「目标丢失/动作变化」检查回调（战车等停止条件里用）

        用最近一张截图（self.device.image）判断，不额外截图：
        攻击循环每轮本来就会截图，最多晚一个循环（约 0.2~1s）发现目标消失。

        :param action: 期望保持的动作，默认 attack；None = 只要求目标还在锁定
        """
        def _check() -> bool:
            image = self.device.image if self.exist_image() else None
            if image is None:
                return False
            if not self.ui_target_locked(image=image):
                logger.debug('Target lost, stop attacking')
                return True
            if action is None:
                return False
            current = self.ui_target_action(image=image)
            if current != action:
                logger.info(f'Target action changed to '
                            f'{ACTION_NAMES_ZH.get(current, current)}, stop attacking')
                return True
            return False

        return _check

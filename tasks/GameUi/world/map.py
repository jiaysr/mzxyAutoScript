# This Python file uses the following encoding: utf-8
"""
世界地图传送导航（MapNavigation）：

- `map_current_location()`  读取主页面右上角的地点与坐标（如 沼泽427,59）
- `map_open_world_map_list()` / `map_close_world_map_list()` 等页面开关
- `map_teleport(name)`      传送到指定地点（列表点地点 -> 确认弹窗 -> 回主页面）
- `map_ensure_location_initial(name)` 确保角色站在某地点的传送落点上（供跑图任务使用）
- `map_open_minimap_and_click_npc(name)` 小地图右侧 NPC 列表点 NPC（人物自动寻路过去）
- `map_wait_walk_arrive()` 等自动寻路走完（坐标稳定即到达）

页面链路：主页面(右上角小地图) -> 小地图弹窗(世界地图) -> 世界地图(列表) -> 世界地图列表(点地点)
传送确认弹窗有两种（特权免费传送 / 花费铜贝传送），确认按钮位置有偏差，
用 OCR 定位「确定」文字点击，失败再退回公共区域固定点击。

地点初始坐标 MAP_INITIAL_POS 为真机实测的传送落点，用于判断是否在某点位的初始位置。
"""
import re
import cv2
from datetime import datetime
from difflib import SequenceMatcher
from time import sleep

from module.atom.ocr import RuleOcr
from module.base.timer import Timer
from module.logger import logger
from tasks.GameUi.assets import GameUiAssets
from tasks.base_task import BaseTask


class MapNavigation(BaseTask, GameUiAssets):
    """世界地图（小地图 / 大地图 / 列表 / 传送）导航能力"""

    # 所有可传送地点（世界地图列表 = 全部地点 - 当前所在地点）
    MAP_LOCATIONS = ('沼泽', '建木城外', '迟步坡', '苍梧', '寿华', '古碑林',
                     '牧野', '万剑冢', '骨牢', '忘川', '域外灵岛')
    # 各地点的传送落点坐标（传送到该地点后的初始位置，2026-09-22 真机实测）
    MAP_INITIAL_POS = {
        '沼泽': (427, 59),
        '建木城外': (200, 165),
        '迟步坡': (87, 275),
        '苍梧': (62, 50),
        '寿华': (137, 279),
        '古碑林': (70, 112),
        '牧野': (55, 420),
        '万剑冢': (437, 258),
        '骨牢': (163, 480),
        '忘川': (412, 375),
        '域外灵岛': (332, 139),
    }
    # 判定“在同一位置”的坐标容差
    MAP_POS_TOLERANCE = 8
    # 传送前列表页等待时间
    MAP_LIST_SETTLE = 0.8
    # OCR 形近字误识修正表（真机实测）：把识别结果里的错误片段替换成正确名称
    # 「万剑冢」的冢常被识别成家（字形相近，放大也救不了），「域」常被识别成或
    MAP_NAME_FIXES = (
        ('万剑家', '万剑冢'),
        ('或外灵岛', '域外灵岛'),
        # 「岛」常被识别成异体字「島」，「莱」常被识别成「菜」
        ('域外灵島', '域外灵岛'),
        ('島', '岛'),
        ('蓬菜', '蓬莱'),
        # 「仙府九重天」的「仙」常被识别成「山」
        ('山府', '仙府'),
        # 副本外地图
        ('沙獄', '沙狱'),
        ('少狱', '沙狱'),
        ('帝玉领', '帝玉岭'),
        ('帝玉領', '帝玉岭'),
        ('単人', '单人'),
        ('單人', '单人'),
        ('雙人', '双人'),
        ('琉璃幻镜', '琉璃幻境'),
        ('琉璃幻培', '琉璃幻境'),
    )

    # 最近一次成功解析的位置（用于 OCR 漏掉分隔符时的坐标拆分消歧，见 map_split_digits）
    _last_map_location = None

    # 当前位置是固定白色文字；快路径只保留白字，做单行识别，不跑文本框检测。
    MAP_LOCATION_COLOR_FILTER = {
        'method': 'HSV',
        'ranges': (((0, 0, 170), (180, 45, 255)),),
        'binary': True,
    }
    MAP_LOCATION_REC_MIN_SCORE = 0.8
    MAP_LOCATION_REC_MAX_LEN = 32
    O_MAP_LOCATION_COLOR = RuleOcr(
        roi=tuple(GameUiAssets.O_MAP_LOCATION.roi),
        area=tuple(GameUiAssets.O_MAP_LOCATION.area),
        mode="Full", method="Default", keyword="",
        name="map_location_color", color_filter=MAP_LOCATION_COLOR_FILTER,
    )

    # ------------------------------------------------------------------ 地点识别
    @classmethod
    def map_fix_name(cls, text: str) -> str:
        """
        修正地点名里的 OCR 形近字误识（如 万剑家 -> 万剑冢）
        """
        if not text:
            return text
        for wrong, right in cls.MAP_NAME_FIXES:
            if wrong in text:
                text = text.replace(wrong, right)
        return text

    @classmethod
    def map_parse_location(cls, text: str, hint=None):
        """
        解析地点文字（如 沼泽427,59 / 古碑林70,112），并修正形近字误识

        :param hint: 上一次的位置 (name, x, y)，OCR 漏掉分隔符时用来自动拆分数字
        :return: (地点名, x, y)；解析失败返回 None
        """
        if not text:
            return None
        # 坐标可能被 OCR 读成任意分隔符（, ； : 等），甚至多出一个分隔符
        # （真机实测 世界之巅221,156 -> 世界之巅221:1:56）。把所有连续的数字段
        # 整体取出来再统一解析，不能只匹配前两段，否则 221:1:56 会被错认成 (221, 1)。
        matches = list(re.finditer(r'\d+(?:\s*[,，;；.．:：~-]\s*\d+)*', text))
        if not matches:
            return None
        # 地点名在坐标前，取最后一组数字作为坐标（避免地点名/其他文字里的数字干扰）
        match = matches[-1]
        name = re.sub(r'[^\u4e00-\u9fa5]', '', text[:match.start()])
        name = cls.map_fix_name(name)
        if not name:
            return None

        digits = ''.join(re.findall(r'\d+', match.group(0)))
        if not digits:
            return None

        # 正常情况：恰好两段、各 1~3 位。其余情况（漏掉分隔符、多出分隔符等）
        # 统一走 map_split_digits，用上一次坐标 hint 消歧。
        groups = re.findall(r'\d+', match.group(0))
        if len(groups) == 2 and len(groups[0]) <= 3 and len(groups[1]) <= 3:
            return name, int(groups[0]), int(groups[1])

        if len(digits) > 6:
            return None
        return cls.map_split_digits(name, digits, hint)

    @staticmethod
    def map_split_digits(name: str, digits: str, hint=None):
        """
        把没有分隔符的数字串拆成 (x, y)
        - 优先用 hint（上一次坐标）选最接近的拆法（角色是连续移动的，几乎不会错）
        - 没有 hint 时优先两个方向位数相近的拆法（坐标 x/y 量级通常接近）
        """
        candidates = []
        for k in range(1, len(digits)):
            left, right = digits[:k], digits[k:]
            if len(left) > 3 or len(right) > 3:
                continue
            if left[0] == '0' or right[0] == '0':
                continue
            candidates.append((int(left), int(right)))
        if not candidates:
            return None
        if hint is not None:
            hx, hy = hint[1], hint[2]
            best = min(candidates, key=lambda c: abs(c[0] - hx) + abs(c[1] - hy))
        else:
            best = min(candidates, key=lambda c: abs(len(str(c[0])) - len(str(c[1]))))
        return name, best[0], best[1]

    def map_current_location_text_fast(self, image) -> str:
        """
        当前位置快路径：白色文字掩膜后只做单行识别，不跑检测模型

        右上角地点/坐标是固定白色文字且只有一行；detect_and_ocr 的检测框和
        224x224 方形放大是纯开销。识别结果仍交给 map_parse_location 校验，
        解析失败就走原来的完整识别，不改变最终语义。
        """
        rule = getattr(self, 'O_MAP_LOCATION_COLOR', None)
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
            logger.debug(f'Fast map location OCR failed: {e}')
            return ''
        text = str(text).strip() if text is not None else ''
        score = float(score) if score is not None else 0.0
        if score != score:  # nan
            score = 0.0
        min_score = float(getattr(self, 'MAP_LOCATION_REC_MIN_SCORE', 0.8))
        max_len = int(getattr(self, 'MAP_LOCATION_REC_MAX_LEN', 32))
        if not text or len(text) > max_len or score < min_score:
            logger.debug(f'Fast map location skipped: [{text}] ({score:.2f})')
            return ''
        return text

    def map_current_location(self, image=None):
        """
        读取主页面右上角当前地点与坐标
        :param image: 可选，传入当前帧则不再重复截图
        :return: (地点名, x, y)；识别失败返回 None
        """
        if image is None:
            self.screenshot()
            image = self.device.image
        # 先走白色文字 rec-only 快路径；解析失败再用完整检测兜底。
        fast_text = self.map_current_location_text_fast(image)
        location = self.map_parse_location(fast_text, hint=self._last_map_location) if fast_text else None
        if location is not None:
            logger.attr('Map current location', f'{fast_text} -> {location} (fast)')
            self._last_map_location = location
            return location
        results = self.O_MAP_LOCATION.detect_and_ocr(image, logDisplay=False)
        text = ''.join(item.ocr_text for item in results)
        location = self.map_parse_location(text, hint=self._last_map_location)
        logger.attr('Map current location', f'{text} -> {location}')
        if location is not None:
            self._last_map_location = location
        return location

    def map_in_location(self, name: str) -> bool:
        """当前是否在指定地点（只看地点名，不看坐标）"""
        location = self.map_current_location()
        if location is None:
            return False
        return self.map_name_match(location[0], name)

    def map_in_location_initial(self, name: str, tolerance: int = None) -> bool:
        """
        当前是否在指定地点的传送落点上（地点名一致且坐标等于实测初始坐标）
        未记录初始坐标时按不在处理（会触发传送）
        """
        location = self.map_current_location()
        if location is None or not self.map_name_match(location[0], name):
            return False
        position = self.MAP_INITIAL_POS.get(name)
        if position is None:
            logger.warning(f'No initial position recorded for [{name}]')
            return False
        return self.map_pos_match(location[1], location[2], position, tolerance)

    def map_name_match(self, ocr_text: str, name: str) -> bool:
        """
        地点名匹配（容忍 OCR 形近字误识）

        - 先按 MAP_NAME_FIXES 修正已知形近字（万剑家 -> 万剑冢）
        - 再只保留汉字比较：地点名里的「[单人]」「[多人]」等括号会被 OCR 丢掉/改写，
          统一去掉非汉字后再比，避免「沙狱[单人]」和「沙狱单人」匹配不上
        - 完全包含：直接命中
        - 相似度 >= 0.75：容忍首字误识
        - 相似度 >= 0.6 且前两字一致：容忍其他形近字误识
        地点名来自固定列表，相互之间差异大，不会误判

        例外是**同一地点的不同变体**（`沙狱外` / `沙狱[单人]` / `沙狱[多人]`）：
        它们前两字全一样，靠相似度必然互相认错，所以「单人/多人/双人」和结尾的「外」
        这两个标记要求两边**完全一致**。
        """
        if not ocr_text or not name:
            return False
        candidate = re.sub(r'[^\u4e00-\u9fa5]', '', self.map_fix_name(ocr_text))
        target = re.sub(r'[^\u4e00-\u9fa5]', '', self.map_fix_name(name))
        if not candidate or not target:
            return False
        # 变体标记必须两边一致：只查「target 有、candidate 没有」会漏掉反方向 ——
        # target 是外图（沙狱外）时它本身不带任何标记，于是落到相似度规则：
        # 「沙狱多」vs「沙狱外」= 0.667 >= 0.6 且前两字相同 -> 被当成同一张图。
        # 2026-11-05 就是这样把「人还在沙狱[多人]里」判成「已经在外图」，
        # 于是没走出去 -> 认错地图 -> 在副本里找万事通找到怪身上 -> 卡死在治疗重试。
        for token in ('单人', '多人', '双人'):
            if (token in target) != (token in candidate):
                return False
        if target.endswith('外') != candidate.endswith('外'):
            return False
        if target in candidate:
            return True
        if len(target) < 2 or len(candidate) < 2:
            return False
        window = candidate[:len(target)]
        ratio = SequenceMatcher(None, window, target).ratio()
        if ratio >= 0.75:
            return True
        return ratio >= 0.6 and window[:2] == target[:2]

    def map_pos_match(self, x: int, y: int, position: tuple, tolerance: int = None) -> bool:
        """坐标是否与记录的初始坐标在同一位置"""
        if tolerance is None:
            tolerance = self.MAP_POS_TOLERANCE
        return abs(x - position[0]) <= tolerance and abs(y - position[1]) <= tolerance

    # ------------------------------------------------------------------ 页面开关
    def map_close_main_popup(self, timeout: float = 6) -> bool:
        """
        关闭主页面上的遮挡弹窗（活动弹窗等）

        活动开启前后游戏会自动弹出活动弹窗，它会盖住右上角地点文字和小地图入口，
        打开地图前必须先关掉（ui_goto 只判断主页面右下角特征，弹窗开着也会认定到达主页面）

        :return: 没有遮挡弹窗返回 True
        """
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            if not self.appear(self.I_PAGE_ACTIVITY):
                return True
            logger.info('Close activity popup on main page')
            self.appear_then_click(self.I_PAGE_ACTIVITY, action=self.C_ACTIVITY_CLOSE, interval=1)
            sleep(0.3)
        logger.warning('Main page popup does not close')
        return False

    def map_open_minimap(self, timeout: float = 8) -> bool:
        """主页面点击右上角小地图，打开小地图弹窗"""
        logger.info('Open minimap')
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            if self.appear(self.I_MAP_MINIMAP_WORLD_MAP):
                return True
            self.click(self.C_MAP_MINIMAP_ENTRY, interval=1)
            sleep(0.2)
        logger.warning('Minimap does not appear')
        return False

    def map_close_minimap(self, timeout: float = 8) -> bool:
        """关闭小地图弹窗（回主页面）"""
        logger.info('Close minimap')
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            if not self.appear(self.I_MAP_MINIMAP_WORLD_MAP):
                return True
            self.appear_then_click(self.I_MAP_POPUP_CLOSE, interval=1)
            sleep(0.2)
        logger.warning('Minimap does not close')
        return False

    def map_close_world_map(self, timeout: float = 8) -> bool:
        """关闭世界地图（回主页面）"""
        logger.info('Close world map')
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            if not self.appear(self.I_MAP_WORLD_MAP_LIST_BUTTON):
                return True
            self.click(self.C_MAP_WORLD_MAP_CLOSE, interval=1)
            sleep(0.2)
        logger.warning('World map does not close')
        return False

    def map_close_world_map_list(self, timeout: float = 8) -> bool:
        """关闭世界地图列表（回世界地图）"""
        logger.info('Close world map list')
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            if not self.appear(self.I_MAP_WORLD_MAP_LIST_PAGE):
                return True
            # 列表行数不同（10/11 行）会让「请选择」面板整体上下浮动约 48px，
            # 关闭按钮不能写死坐标，按绿X模板的实际匹配位置点
            self.appear_then_click(self.I_MAP_WORLD_MAP_LIST_CLOSE_ICON, interval=1)
            sleep(0.2)
        logger.warning('World map list does not close')
        return False

    def map_open_world_map_list(self, timeout: float = 25) -> bool:
        """
        打开世界地图列表：主页面 -> 小地图 -> 世界地图 -> 列表
        （已经在小地图/世界地图/列表页时会自动续接）
        """
        logger.hr('Open world map list')
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            if self.appear(self.I_MAP_WORLD_MAP_LIST_PAGE):
                logger.info('World map list is open')
                self.device.sleep(self.MAP_LIST_SETTLE)
                return True
            # 页面没识别出来时会反复点同一个按钮，清掉点击记录避免撞上
            # 框架的「同一按钮 10 次」连点保护（GameTooManyClickError）
            self.device.click_record_clear()
            if self.appear(self.I_MAP_MINIMAP_WORLD_MAP):
                # 小地图弹窗：点「世界地图」
                self.appear_then_click(self.I_MAP_MINIMAP_WORLD_MAP, interval=1)
            elif self.appear(self.I_MAP_WORLD_MAP_LIST_BUTTON):
                # 世界地图：点「列表」
                self.appear_then_click(self.I_MAP_WORLD_MAP_LIST_BUTTON, interval=1)
            else:
                # 主页面：点右上角小地图入口
                self.click(self.C_MAP_MINIMAP_ENTRY, interval=1)
            sleep(0.3)
        logger.warning('World map list does not appear')
        return False

    # ------------------------------------------------------------------ 小地图视口平移
    # 地图内容区（1280x720 固定布局）
    MAP_CONTENT_REGION = (160, 115, 785, 525)
    # 四边箭头检测 ROI：箭头只是「该侧还有内容」的边界指示，不可点击
    MAP_ARROW_REGIONS = {
        'top': (510, 86, 60, 24),
        'right': (910, 345, 30, 30),
        'bottom': (510, 612, 60, 24),
        'left': (137, 345, 30, 30),
    }
    MAP_ARROW_MIN_PIXELS = 60
    # 到某角落时，这两个方向的箭头应消失（已到该侧边界）
    MAP_CORNER_ABSENT_ARROWS = {
        'bottom_left': ('left', 'bottom'),
        'top_left': ('left', 'top'),
        'top_right': ('top', 'right'),
        'bottom_right': ('right', 'bottom'),
    }
    # 拖动地图内容把视口推向目标角落（视口移动方向与内容拖动方向相反）
    MAP_CORNER_DRAGS = {
        'bottom_left': ((550, 450), (800, 200)),
        'top_left': ((550, 300), (800, 550)),
        'top_right': ((750, 300), (500, 550)),
        'bottom_right': ((750, 450), (500, 200)),
    }
    # 单轴地图：只在对应轴拖动，避免另一轴永远不消失导致误判
    MAP_HORIZONTAL_DRAGS = {
        'left': ((550, 400), (800, 400)),   # 内容右拖 -> 视口左移
        'right': ((750, 400), (500, 400)),
    }
    MAP_VERTICAL_DRAGS = {
        'bottom': ((620, 450), (620, 200)),  # 内容上拖 -> 视口下移
        'top': ((620, 300), (620, 550)),
    }
    MAP_PAN_HOLD = 0.2
    MAP_PAN_SETTLE = 1.0
    MAP_PAN_MAX_DRAGS = 4

    def map_open_minimap_tap(self, timeout: float = 8) -> bool:
        """
        打开小地图（入口用 ADB tap）。

        部分模拟器（LDPlayer）minitouch 上报 max_pressure=2，框架的
        click_minitouch 会因随机压力范围无效而失败；这里只点一次入口，
        用 ADB tap 规避，后续地图平移仍然使用 minitouch 拖动。
        """
        logger.info('Open minimap (adb tap)')
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            if self.appear(self.I_MAP_MINIMAP_WORLD_MAP):
                return True
            x, y = self.C_MAP_MINIMAP_ENTRY.coord()
            self.device.click_adb(x, y)
            self.device.click_record_clear()
            sleep(0.3)
        logger.warning('Minimap does not appear')
        return False

    def map_minimap_arrows(self) -> set:
        """
        识别小地图四边边界箭头，返回 {'top','right','bottom','left'} 的子集

        优先用录制的箭头模板匹配（I_ITEM_7..10）；地图底色和箭头颜色相近时，
        纯颜色阈值会把地图纹理误判成箭头（忘川实测左箭头误报）。模板全都没命中时
        再退回颜色判断，兼容其它地图。
        """
        if self.device.image is None:
            self.screenshot()
        image = self.device.image
        arrows = set()
        for side, rule in (
                ('top', self.I_ITEM_7),
                ('left', self.I_ITEM_8),
                ('bottom', self.I_ITEM_9),
                ('right', self.I_ITEM_10),
        ):
            if rule.match(image):
                arrows.add(side)
        if arrows:
            return arrows
        return self._map_minimap_arrows_color(image)

    def _map_minimap_arrows_color(self, image) -> set:
        """颜色阈值兜底：模板一个都没命中时使用"""
        hsv = cv2.cvtColor(image, cv2.COLOR_RGB2HSV)
        mask = cv2.inRange(hsv, (95, 120, 120), (125, 255, 255))
        arrows = set()
        for side, (x, y, w, h) in self.MAP_ARROW_REGIONS.items():
            if int((mask[y:y + h, x:x + w] > 0).sum()) >= self.MAP_ARROW_MIN_PIXELS:
                arrows.add(side)
        return arrows

    @classmethod
    def map_corner_plan(cls, corner: str, arrows):
        """
        根据当前四边箭头计算判角条件和拖动方向。

        箭头即可滚动轴的证据：出现 left/right 说明横向可滚，
        出现 top/bottom 说明纵向可滚。单轴地图只保留该轴的判据和拖动，
        否则另一轴箭头永远不出现，会被误判为“还没到角落”。

        :return: (absent, drag, horizontal, vertical)
                 absent=到达该角落尚需消失的箭头集合；
                 drag=本次拖动 (start,end)，None 表示无需拖动
        """
        arrows = set(arrows or ())
        horizontal = bool({'left', 'right'} & arrows)
        vertical = bool({'top', 'bottom'} & arrows)
        absent = set(cls.MAP_CORNER_ABSENT_ARROWS[corner])
        if not horizontal:
            absent -= {'left', 'right'}
        if not vertical:
            absent -= {'top', 'bottom'}
        drag = None
        if absent:
            if horizontal and vertical:
                drag = cls.MAP_CORNER_DRAGS[corner]
            elif horizontal:
                side = 'left' if corner in ('bottom_left', 'top_left') else 'right'
                drag = cls.MAP_HORIZONTAL_DRAGS[side]
            elif vertical:
                side = 'bottom' if corner in ('bottom_left', 'bottom_right') else 'top'
                drag = cls.MAP_VERTICAL_DRAGS[side]
        return absent, drag, horizontal, vertical

    def map_pan_to_corner(self, corner: str, max_drags: int = None,
                          settle: float = None) -> bool:
        """
        在小地图打开状态下，把地图视口拖到指定角落：
        bottom_left / top_left / top_right / bottom_right。

        只拖动地图内容，不点击地图点位，不会移动角色。
        用四边箭头做反馈：到达角落时，该侧箭头应当消失。
        兼容仅横向可滚、仅竖向可滚的地图（单轴地图四角退化为左右/上下边缘）。
        小地图未打开时会先自动打开。
        """
        if corner not in self.MAP_CORNER_ABSENT_ARROWS:
            logger.warning(f'Unknown minimap corner: {corner}')
            return False
        self.screenshot()
        if not self.appear(self.I_MAP_MINIMAP_WORLD_MAP):
            logger.info('Minimap is not open, opening')
            if not self.map_open_minimap_tap():
                logger.warning('Minimap is not open and failed to open')
                return False

        max_drags = max_drags if max_drags is not None else self.MAP_PAN_MAX_DRAGS
        settle = settle if settle is not None else self.MAP_PAN_SETTLE
        arrows = set()
        for attempt in range(max_drags + 1):
            self.screenshot()
            arrows = self.map_minimap_arrows()
            absent, drag, horizontal, vertical = self.map_corner_plan(corner, arrows)
            logger.attr('Minimap arrows', ','.join(sorted(arrows)) or 'none')
            logger.attr('Minimap pan axes',
                        f'horizontal={horizontal} vertical={vertical}')
            if not absent:
                logger.info(f'Minimap corner [{corner}] reached (target axis not scrollable)')
                return True
            if not (absent & arrows):
                logger.info(f'Minimap corner [{corner}] reached')
                return True
            if attempt >= max_drags:
                break
            if drag is None:
                logger.warning(f'No drag direction for [{corner}], arrows={sorted(arrows)}')
                break
            start, end = drag
            logger.info(f'Minimap pan to [{corner}] drag {start} -> {end} '
                        f'({attempt + 1}/{max_drags})')
            self.device.hold_drag(start, end, hold=self.MAP_PAN_HOLD,
                                  control_name='map_pan_corner')
            self.device.click_record_clear()
            self.device.sleep(settle)
        logger.warning(f'Minimap corner [{corner}] not reached, arrows={sorted(arrows)}')
        return False

    def map_pan_four_corners(self, corners=None) -> bool:
        """
        打开小地图并依次滑到四个角落（默认左下 -> 左上 -> 右上 -> 右下）。

        只平移地图视口，不点击地图点位，不会移动角色；结束后小地图保持打开。
        """
        logger.hr('Minimap four corners')
        if not self.map_open_minimap_tap():
            return False
        corners = corners or ('bottom_left', 'top_left', 'top_right', 'bottom_right')
        for corner in corners:
            if not self.map_pan_to_corner(corner):
                return False
        return True

    # ------------------------------------------------------------------ 传送
    def map_find_list_location(self, name: str):
        """
        在世界地图列表里查找目标地点
        :return: (x, y) 地点名文字中心（可点击）；未找到返回 None
        """
        self.screenshot()
        results = self.O_MAP_WORLD_MAP_LIST.detect_and_ocr(self.device.image, logDisplay=False)
        roi = self.O_MAP_WORLD_MAP_LIST.roi
        for item in results:
            text = item.ocr_text.strip()
            if not self.map_name_match(text, name):
                continue
            box = item.box
            x = (min(point[0] for point in box) + max(point[0] for point in box)) / 2 + roi[0]
            y = (min(point[1] for point in box) + max(point[1] for point in box)) / 2 + roi[1]
            logger.info(f'Teleport target [{text}] found at ({x:.0f}, {y:.0f})')
            return x, y
        logger.warning(f'Teleport target [{name}] not found in world map list')
        return None

    def map_confirm_teleport(self, timeout: float = 8) -> bool:
        """
        等待传送确认弹窗并点击「确定」
        两种弹窗：特权免费传送（两行文案，按钮偏下）/ 花费铜贝传送（一行文案，按钮偏上）
        """
        timer = Timer(timeout).start()
        while not timer.reached():
            self.screenshot()
            results = self.O_MAP_TELEPORT_DIALOG.detect_and_ocr(self.device.image, logDisplay=False)
            texts = [item.ocr_text for item in results]
            if not any('传送' in text for text in texts):
                sleep(0.3)
                continue
            text = ''.join(texts)
            if '铜贝' in text:
                logger.info(f'Paid teleport dialog: [{text}]')
            else:
                logger.info(f'Free teleport dialog: [{text}]')
            # 优先 OCR 定位「确定」按钮（兼容两种弹窗的按钮位置偏差）
            if self.ocr_appear_click(self.O_MAP_DIALOG_CONFIRM):
                logger.info('Click teleport confirm by OCR')
                return True
            # 兜底：两种弹窗「确定」按钮的公共区域
            x, y = self.C_MAP_TELEPORT_CONFIRM.coord()
            logger.info(f'Click teleport confirm fallback at ({x}, {y})')
            self.device.click(x=x, y=y, control_name='map_teleport_confirm')
            self.device.click_record_clear()
            return True
        logger.warning('Teleport confirm dialog does not appear')
        return False

    def map_teleport(self, name: str, timeout: int = 60) -> bool:
        """
        传送到指定地点（主页面/小地图/世界地图/列表页均可发起）
        :return: 传送成功（主页面地点文字已变为目标地点）返回 True
        """
        logger.hr(f'Teleport to {name}')
        if name not in self.MAP_LOCATIONS:
            logger.warning(f'Unknown teleport location [{name}]')
        if not self.map_open_world_map_list():
            return False
        coord = self.map_find_list_location(name)
        if coord is None:
            # 列表不含当前所在地点，已经在该地点则视为成功
            if self.map_in_location(name):
                logger.info(f'Already at [{name}], no teleport needed')
                self.map_close_world_map_list()
                return True
            self.map_close_world_map_list()
            return False
        logger.info(f'Click teleport target [{name}] at ({coord[0]:.0f}, {coord[1]:.0f})')
        self.device.click(x=coord[0], y=coord[1], control_name=f'map_teleport_{name}')
        self.device.click_record_clear()
        # 点地点后列表页自动关闭并弹出确认弹窗
        self.ui_reset_current_page()
        if not self.map_confirm_teleport():
            return False
        # 确认后传送，等待主页面地点文字变成目标地点
        # 这里是纯等待循环（没有点击），需要主动清理卡死记录，否则 60s 会被判定为游戏卡死
        timer = Timer(timeout).start()
        while not timer.reached():
            self.device.stuck_record_clear()
            location = self.map_current_location()
            if location and self.map_name_match(location[0], name):
                logger.info(f'Teleported to [{location[0]}] {location[1]},{location[2]}')
                self.ui_reset_current_page()
                return True
            sleep(0.5)
        logger.warning(f'Teleport to [{name}] timeout')
        return False

    def map_ensure_location_initial(self, name: str) -> bool:
        """
        确保角色站在指定地点的传送落点（初始位置）上：
        - 在目标地点且坐标等于实测初始坐标 -> 不动
        - 在目标地点但不在初始位置 -> 先传送到其他地点，再传送回来
        - 不在目标地点 -> 直接传送
        """
        logger.hr(f'Ensure location [{name}] initial position')
        location = self.map_current_location()
        if location is not None and self.map_name_match(location[0], name):
            position = self.MAP_INITIAL_POS.get(name)
            if position is None:
                logger.warning(f'No initial position recorded for [{name}], skip check')
                return True
            if self.map_pos_match(location[1], location[2], position):
                logger.info(f'Already at [{name}] initial position {location[1]},{location[2]}')
                return True
            relay = self.map_relay_location(name)
            logger.info(f'At [{name}] {location[1]},{location[2]} but not initial '
                        f'{position[0]},{position[1]}, teleport to [{relay}] first')
            if not self.map_teleport(relay):
                return False
        return self.map_teleport(name)

    def map_relay_location(self, name: str) -> str:
        """取一个不同于 name 的中转地点（用于离开当前地点后重新传送回来）"""
        for location in self.MAP_LOCATIONS:
            if location != name:
                return location
        return name

    # ------------------------------------------------------------------ 小地图 NPC
    # 小地图右侧 NPC 列表区域（列表内容区，不含边框；各地图小地图弹窗布局一致）
    MAP_NPC_LIST_REGION = (950, 180, 170, 420)
    # NPC 列表最多翻多少屏（每次 2 行，到底会自动停）
    MAP_NPC_LIST_MAX_SWIPE = 12
    # 列表行距 = NPC 区域 68px + 间隙 10px（真机实测），每次滚 2 行 = 156px
    MAP_NPC_LIST_ROW_PITCH = 78
    MAP_NPC_LIST_SWIPE_ROWS = 2
    # 拖动到底后按住的时间：抵消松手惯性（快速滑动一滑即抬，实测拖 240px 会甩出整整一屏）
    MAP_NPC_LIST_HOLD = 0.4
    # 滚完等列表停稳的固定等待（实测惯性 0.6~0.9s 内停住）
    MAP_NPC_LIST_SETTLE_SLEEP = 1.0

    def map_open_minimap_and_click_npc(self, npc_name: str, max_swipe: int = None,
                                       region: tuple = None) -> bool:
        """
        开小地图 -> NPC 列表滑动找 npc_name -> 点击 -> 关小地图

        点完 NPC 后人物会自动寻路走到 NPC 处，调用方再用 map_wait_walk_arrive 等走完。
        :param region: NPC 列表区域；不同地图的小地图窗口宽度不同，默认用 MAP_NPC_LIST_REGION
        """
        logger.hr(f'Find NPC [{npc_name}] in minimap')
        self.map_close_minimap()
        self.device.sleep(0.3)
        if not self.map_open_minimap():
            logger.error('Minimap does not open')
            return False
        try:
            return self.map_minimap_find_npc_click(npc_name, max_swipe=max_swipe,
                                                   region=region)
        finally:
            # 点完 NPC 后人物自动寻路，小地图会自己关；这里先主动关掉，
            # 否则小地图盖住地图画面，寻路途中的坐标读取都看不到
            self.map_close_minimap()

    def map_minimap_find_npc_click(self, npc_name: str, max_swipe: int = None,
                                   region: tuple = None) -> bool:
        """
        在小地图右侧 NPC 列表里找 npc_name 并点击（列表可上下滚动）

        用 detect_and_ocr 拿全部文本框自己做包含判断，不用 ocr_appear：
        框架的 Full 模式在整串不匹配时会退化成逐字符匹配，几乎总返回 True。
        """
        max_swipe = max_swipe if max_swipe is not None else self.MAP_NPC_LIST_MAX_SWIPE
        region = region if region is not None else self.MAP_NPC_LIST_REGION
        last_signature = None
        for attempt in range(1, max_swipe + 1):
            self.reset_records()
            self.screenshot()
            coord = self.map_minimap_npc_locate(npc_name, region)
            if coord is not None:
                logger.attr(f'NPC [{npc_name}] found at {attempt}th scan', f'{coord[0]:.0f},{coord[1]:.0f}')
                self.device.click(x=coord[0], y=coord[1], control_name=f'minimap_npc_{npc_name}')
                self.device.click_record_clear()
                return True
            # 列表内容没变 = 已经到底
            signature = self.map_minimap_npc_signature(region)
            if signature == last_signature:
                logger.warning(f'NPC list does not scroll any more, [{npc_name}] not found')
                return False
            last_signature = signature
            logger.info(f'NPC [{npc_name}] not on screen {attempt}, scroll list down')
            self.map_minimap_npc_swipe_down(region)
        logger.error(f'NPC [{npc_name}] not found after {max_swipe} scrolls')
        return False

    def map_minimap_npc_locate(self, npc_name: str, region: tuple = None):
        """
        在 NPC 列表区域 OCR 找 npc_name，返回可点击坐标；没找到返回 None

        命中判定用 ocr_name_match / ocr_name_pick（容忍 OCR 形近字、丢字）。
        """
        rule = self.O_MAP_MINIMAP_NPC_TEXT
        roi = region if region is not None else self.MAP_NPC_LIST_REGION
        old_roi = rule.roi
        try:
            rule.roi = roi
            results = rule.detect_and_ocr(self.device.image, logDisplay=False)
        finally:
            rule.roi = old_roi
        texts = [item.ocr_text.strip() for item in results]
        logger.info(f'NPC list texts: {texts}')
        for item in results:
            text = item.ocr_text.strip()
            if not text:
                continue
            if not (self.ocr_name_match(text, npc_name) or self.ocr_name_pick(text, [npc_name])):
                continue
            xs = [point[0] for point in item.box]
            ys = [point[1] for point in item.box]
            x = (min(xs) + max(xs)) / 2 + roi[0]
            y = (min(ys) + max(ys)) / 2 + roi[1]
            return int(x), int(y)
        return None

    def map_minimap_npc_signature(self, region: tuple = None) -> tuple:
        """当前列表可见文本的签名，用来判断滑动是否还有效（到底/卡住）"""
        rule = self.O_MAP_MINIMAP_NPC_TEXT
        old_roi = rule.roi
        try:
            rule.roi = region if region is not None else self.MAP_NPC_LIST_REGION
            results = rule.detect_and_ocr(self.device.image, logDisplay=False)
        finally:
            rule.roi = old_roi
        return tuple(sorted(item.ocr_text.strip() for item in results))

    def map_minimap_npc_swipe_down(self, region: tuple = None) -> None:
        """
        NPC 列表往下滚 2 行（156px）

        必须用「拖动到底按住再抬手」而不是快速滑动：minitouch 的 swipe 一滑即抬，
        实测同样拖 240px 会因惯性甩出整整一屏（>429px），目标行在两次采样之间被跳过；
        按住 0.4s 再抬手则惯性被吃掉，实测拖 156px 只滚 ~215px（≈2.8 行 < 一屏），
        相邻两次采样必定有重叠。滚完等列表停稳（实测 0.6~0.9s）再让上层识别。
        """
        x0, y0, w, h = region if region is not None else self.MAP_NPC_LIST_REGION
        center_x = x0 + w // 2
        distance = self.MAP_NPC_LIST_ROW_PITCH * self.MAP_NPC_LIST_SWIPE_ROWS
        start_y = y0 + h - 40
        end_y = start_y - distance
        logger.info(f'Scroll NPC list: ({center_x},{start_y}) -> ({center_x},{end_y}) hold={self.MAP_NPC_LIST_HOLD}s')
        self.device.hold_drag((center_x, start_y), (center_x, end_y),
                              hold=self.MAP_NPC_LIST_HOLD, control_name='minimap_npc_list')
        self.device.click_record_clear()
        self.device.sleep(self.MAP_NPC_LIST_SETTLE_SLEEP)

    def map_wait_walk_arrive(self, stable_time: int = 3, timeout: int = 120,
                             tolerance: int = 2):
        """
        等自动寻路走完：右上角坐标在 tolerance 内稳定 stable_time 秒视为到达

        点完小地图 NPC 后人物自动寻路，用这个方法等走到 NPC 处。
        :return: 到达的位置 (地点名, x, y)；超时返回 None
        """
        logger.hr('Wait auto-walk arrive')
        timer = Timer(timeout).start()
        stable_since = None
        last = None
        while not timer.reached():
            self.reset_records()
            location = self.map_move_read_pos()
            if location is None:
                self.device.sleep(1)
                continue
            if (last is not None and self.map_name_match(location[0], last[0])
                    and abs(location[1] - last[1]) <= tolerance
                    and abs(location[2] - last[2]) <= tolerance):
                if stable_since is None:
                    stable_since = datetime.now()
                elif (datetime.now() - stable_since).total_seconds() >= stable_time:
                    logger.info(f'Arrived at [{location[0]}] {location[1]},{location[2]}')
                    return location
            else:
                stable_since = None
            last = location
            self.device.sleep(1)
        logger.warning('Auto-walk arrive timeout')
        return None

# -*- coding: utf-8 -*-
"""限时活动页面测试：页面注册 + 钓鱼 tab 的 BFS 寻路"""
from types import SimpleNamespace

from module.ocr.base_ocr import OcrMode
from tasks.GameUi.assets import GameUiAssets as G
from tasks.GameUi.core.engine import NavigationEngine
from tasks.GameUi.pages.page import (PageRegistry, page_activity_active,
                                     page_activity_notice, page_main)
from tasks.GameUi.pages.targets import LimitedTimeTabTarget, MenuTarget
from tasks.LimitedTime.page import (page_limited_time,
                                    page_limited_time_fishing)


def _engine():
    """只用页面图做 BFS 的导航引擎替身（不连设备）"""
    engine = SimpleNamespace()
    engine.ui_pages = PageRegistry.all()
    engine.ui_module_homes = lambda: NavigationEngine.ui_module_homes(engine)
    engine.ui_page_links = lambda page: NavigationEngine.ui_page_links(engine, page)
    return engine


def test_path_from_main_page_to_fishing_tab():
    paths = NavigationEngine.build_reverse_path_dict(_engine(), page_limited_time_fishing)
    assert paths[page_main] == [page_main, page_limited_time,
                                page_limited_time_fishing]


def test_path_from_active_page_closes_popup_first():
    # 普通活动弹窗（活跃）挡路时，先回主页面关掉它，再进限时弹窗
    paths = NavigationEngine.build_reverse_path_dict(_engine(), page_limited_time_fishing)
    assert paths[page_activity_active] == [page_activity_active, page_main,
                                           page_limited_time,
                                           page_limited_time_fishing]


def test_path_from_notice_page_closes_popup_first():
    paths = NavigationEngine.build_reverse_path_dict(_engine(), page_limited_time_fishing)
    assert paths[page_activity_notice] == [page_activity_notice, page_main,
                                           page_limited_time,
                                           page_limited_time_fishing]


def test_links_use_menu_and_limited_time_tab_targets():
    assert isinstance(page_main.links.get(page_limited_time), MenuTarget)
    assert isinstance(page_limited_time.links.get(page_limited_time_fishing),
                      LimitedTimeTabTarget)


def test_limited_time_page_uses_ocr_mark():
    assert G.O_LIMITED_TIME_MARK in page_limited_time.check_button


def test_limited_time_mark_matches_fishing_tab_in_whole_tab_bar():
    # 首个 tab 会随活动轮换（曾经是吸灵活动，现在是积分活动），
    # 页面特征必须匹配整条 tab 栏里的「渔乐无穷」，不能绑死在第一个 tab 上
    mark = G.O_LIMITED_TIME_MARK
    assert mark.mode == OcrMode.FULL
    assert mark.keyword == '渔乐无穷'
    x, y, w, h = mark.roi
    # 当前 4 个 tab 时「渔乐无穷」中心约在 x≈955，ROI 必须覆盖到
    assert x <= 900 and x + w >= 1030


def test_limited_time_tab_roi_covers_third_tab():
    # 当前 4 个 tab（积分活动/吸灵活动/荣誉翻倍/渔乐无穷）最右侧到 x≈1030；
    # ROI 右边界不够会把文字截断，tab 点击和页面特征都会失效
    x, y, w, h = G.O_LIMITED_TIME_TABS.roi
    assert x + w >= 1030


def test_engine_dispatches_limited_time_tab_target():
    calls = []
    engine = SimpleNamespace()
    engine.maybe_screenshot = lambda *args, **kwargs: None
    engine.ui_limited_time_tab_click = lambda name: calls.append(name) or True

    operated = NavigationEngine.appear_then_operate(
        engine, LimitedTimeTabTarget('渔乐无穷'))

    assert operated is True
    assert calls == ['渔乐无穷']

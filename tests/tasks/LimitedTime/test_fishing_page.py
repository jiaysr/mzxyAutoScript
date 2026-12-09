# -*- coding: utf-8 -*-
"""限时活动页面测试：页面注册 + 钓鱼 tab 的 BFS 寻路"""
from types import SimpleNamespace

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


def test_limited_time_tab_roi_covers_third_tab():
    # 「渔乐无穷」中心在 x≈684；ROI 右边界不够会把文字截断成「渔牙」
    x, y, w, h = G.O_LIMITED_TIME_TABS.roi
    assert x + w >= 800


def test_engine_dispatches_limited_time_tab_target():
    calls = []
    engine = SimpleNamespace()
    engine.maybe_screenshot = lambda *args, **kwargs: None
    engine.ui_limited_time_tab_click = lambda name: calls.append(name) or True

    operated = NavigationEngine.appear_then_operate(
        engine, LimitedTimeTabTarget('渔乐无穷'))

    assert operated is True
    assert calls == ['渔乐无穷']

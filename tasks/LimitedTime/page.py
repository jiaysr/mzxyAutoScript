# -*- coding: utf-8 -*-
"""
限时活动弹窗页面定义（吸灵活动 / 荣誉翻倍 / 渔乐无穷）

- page_limited_time: 限时活动弹窗容器（顶部 tab 栏出现「渔乐无穷」做特征，
  不随当前选中的 tab、首个 tab 的轮换变化）
- page_limited_time_fishing: 渔乐无穷 tab（「前往钓鱼」按钮做特征）

这样钓鱼任务可以直接 ui_goto(page_limited_time_fishing)：
主页面 -> 点右上角「限时」图标 -> 点「渔乐无穷」tab。
如果当前停在普通活动弹窗（公告/活动/活跃/排行），BFS 会先走
page_activity_* -> page_main（右上角绿X）关掉它，再进限时弹窗，
不会再出现「限时」图标点不动/停在活跃页的问题。
"""
from tasks.GameUi.assets import GameUiAssets as G
from tasks.GameUi.pages.page import Page, PageRegistry, page_main
from tasks.GameUi.pages.targets import MenuTarget, LimitedTimeTabTarget
from tasks.LimitedTime.Fishing.assets import FishingAssets as F

# 具体 tab 页在前，容器页在后（与 DailySignIn 奖励弹窗的注册顺序一致）
page_limited_time_fishing = Page(F.I_FISHING_ENTER)
page_limited_time = Page([G.O_LIMITED_TIME_MARK, F.I_FISHING_ENTER])

# 主页面菜单展开后点「限时」图标 -> 限时活动弹窗
page_main.link(button=MenuTarget(G.I_LIMITED_TIME_ICON), destination=page_limited_time)

# 弹窗内切换顶部 tab；两个 tab 都能点右上角绿 X 关闭回主页面
page_limited_time.link(button=LimitedTimeTabTarget('渔乐无穷'),
                       destination=page_limited_time_fishing)
page_limited_time_fishing.link(button=LimitedTimeTabTarget('吸灵活动'),
                               destination=page_limited_time)
page_limited_time.link(button=G.C_ACTIVITY_CLOSE, destination=page_main)
page_limited_time_fishing.link(button=G.C_ACTIVITY_CLOSE, destination=page_main)

# 任务 page.py 是运行时导入的，天然排在基础页面后面；这里插到注册表最前面，
# 避免 ui_get_current_page 先把限时弹窗误判成普通活动弹窗（两者共用右上角绿X）。
_front_pages = [page_limited_time_fishing, page_limited_time]
_registry = PageRegistry._registry
for _page in _front_pages:
    if _page in _registry:
        _registry.remove(_page)
_registry[0:0] = _front_pages

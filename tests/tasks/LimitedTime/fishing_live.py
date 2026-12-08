# -*- coding: utf-8 -*-
"""
钓鱼活动真机测试（不参与 pytest 收集）

安全版：不会主动离开活动地图，也不会在活动时间外点「前往钓鱼」。
测试内容：
1. 读取当前位置和任务配置的钓鱼点坐标
2. 如果人物已经在钓鱼广场，测试小地图坐标寻路到配置坐标
3. 打开右上角菜单 -> 限时 -> 渔乐无穷，确认「前往钓鱼」按钮能被识别，然后关闭弹窗

活动地图只能在 13:15-13:35 / 22:15-22:35 进入；非活动时间游戏会弹
「现在不是钓鱼活动开启的时间」，所以本脚本不会在非活动时间点进入按钮。
运行：toolkit\\python.exe -m tests.tasks.LimitedTime.fishing_live
"""
from module.base.utils import save_image
from module.config.config import Config
from module.device.device import Device
from module.logger import logger
from tasks.LimitedTime.Fishing.script_task import ScriptTask


if __name__ == '__main__':
    config = Config('oas1')
    device = Device(config)
    task = ScriptTask(config, device)

    task.screenshot()
    logger.attr('Current location', task.map_current_location())
    logger.attr('Configured fishing coord',
               task.config.fishing.fishing_config.fishing_coord)

    if task.map_in_location(task.FISHING_MAP):
        logger.info('人物在钓鱼广场，测试移动到配置的钓鱼点')
        task.ensure_fishing_position()
        task.screenshot()
        logger.attr('After move', task.map_current_location())
    else:
        logger.warning('人物不在钓鱼广场；活动地图仅 13:15-13:35 / 22:15-22:35 可进入')

    logger.info('测试限时活动页和「前往钓鱼」按钮识别')
    if task.ui_menu_click(task.I_LIMITED_TIME_ICON, timeout=8):
        if task.ui_limited_time_tab_click('渔乐无穷', max_swipe=4):
            ok = task.wait_until_appear(task.I_FISHING_ENTER, wait_time=6)
            logger.attr('Fishing enter button', ok)
        task.close_limited_time_popup()

    task.screenshot()
    save_image(task.device.image, 'log/fishing_live_final.png')
    logger.info('钓鱼活动真机测试完成，最终截图：log/fishing_live_final.png')

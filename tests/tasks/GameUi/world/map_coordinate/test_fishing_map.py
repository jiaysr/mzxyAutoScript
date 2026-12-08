# -*- coding: utf-8 -*-
"""钓鱼广场地图标定数据回归测试（不连设备）"""
import pytest

from tasks.GameUi.world.map_coordinate.calibration import (MapCalibration,
                                                           load_map_database)
from tasks.GameUi.world.map_coordinate.viewport import Viewport


# MapTest 录制时的视口（log/map_samples/钓鱼广场_20261208_223801.json）
FISHING_VIEWPORT = Viewport(262, 105, 554, 510, 1.0)
FISHING_COORD = (128, 207)


def test_fishing_map_is_recorded():
    maps = load_map_database()
    assert '钓鱼广场' in maps
    views = maps['钓鱼广场']['views']
    assert len(views['top_left']) == 4
    assert len(views['bottom_right']) == 3
    assert views['top_left'][0] == {'screen': [396, 293], 'coord': [78, 110]}


def test_fishing_map_fits_and_covers_target():
    data = load_map_database()['钓鱼广场']
    calibration = MapCalibration.fit('钓鱼广场', data['views'], FISHING_VIEWPORT)

    assert calibration.scale_px_per_coord[0] == pytest.approx(1.68, abs=0.03)
    assert calibration.scale_px_per_coord[1] == pytest.approx(1.69, abs=0.03)
    assert set(calibration.views) == {'top_left', 'bottom_right'}

    view, (x, y) = calibration.select_view(FISHING_COORD, FISHING_VIEWPORT)
    assert view in {'top_left', 'bottom_right'}
    assert FISHING_VIEWPORT.left + 8 <= x < FISHING_VIEWPORT.right - 8
    assert FISHING_VIEWPORT.top + 8 <= y < FISHING_VIEWPORT.bottom - 8

# This Python file uses the following encoding: utf-8
"""
钓鱼按钮状态识别（纯逻辑，不连设备）

按钮区域固定为 581,508,117,119，圆形按钮中间是鱼，外围是蓝色水光：
- 按钮存在：区域内蓝色像素占比明显（沙子背景是黄褐色，蓝色占比接近 0）；
- 可点击：蓝色区域整体亮度高；冷却中时整块按钮被压暗（真机截图 V 均值约 100 vs 163~212）。

截图来自 2026-12-08 真机：
    可点击：V(蓝色像素) = 157 / 163 / 190 / 201 / 210 / 212
    冷却中：V(蓝色像素) = 99 / 99
阈值取 130，落在两者中间。
"""
import cv2
import numpy as np

FISHING_BUTTON_ROI = (581, 508, 117, 119)
# 裁掉按钮圆角外的沙子/背景，只看按钮内部
FISHING_BUTTON_MARGIN = 25
# 蓝色像素判据：B 明显大于 R（RGB 截图）
FISHING_BUTTON_BLUE_DELTA = 10
# 蓝色像素占比低于该值视为按钮不存在（沙子/水面等背景）
FISHING_BUTTON_BLUE_RATIO = 0.25
# 蓝色像素 V 均值低于该值视为冷却中
FISHING_BUTTON_READY_VALUE = 130.0


def fishing_button_metrics(image, roi=FISHING_BUTTON_ROI,
                           margin: int = FISHING_BUTTON_MARGIN) -> tuple[float, float]:
    """
    返回 (蓝色像素占比, 蓝色像素 V 均值)

    :param image: RGB 截图（device.image）
    """
    x, y, w, h = roi
    x += margin
    y += margin
    w -= margin * 2
    h -= margin * 2
    if w <= 0 or h <= 0:
        return 0.0, 0.0
    crop = image[y:y + h, x:x + w]
    if crop is None or crop.size == 0:
        return 0.0, 0.0

    r = crop[:, :, 0].astype(np.int16)
    b = crop[:, :, 2].astype(np.int16)
    blue = (b - r) > FISHING_BUTTON_BLUE_DELTA
    ratio = float(blue.mean())
    if not blue.any():
        return ratio, 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    value = float(hsv[:, :, 2][blue].mean())
    return ratio, value


def fishing_button_state(image, roi=FISHING_BUTTON_ROI,
                         margin: int = FISHING_BUTTON_MARGIN
                         ) -> tuple[bool, bool, float]:
    """
    返回 (按钮是否存在, 是否可点击, 亮度分)

    按钮不存在时后两项为 False/0.0；冷却中时 present=True, ready=False。
    """
    ratio, value = fishing_button_metrics(image, roi=roi, margin=margin)
    present = ratio >= FISHING_BUTTON_BLUE_RATIO
    ready = present and value >= FISHING_BUTTON_READY_VALUE
    return present, ready, value

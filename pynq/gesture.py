# -*- coding: utf-8 -*-
"""
gesture.py -- PS 端手勢辨識（輪廓 / 凸包 / 凸缺陷 / 手指數）與 LED 對應

假設：手掌朝向鏡頭、手指朝上、手腕在畫面下方；建議穿長袖、單色背景。
"""
import math
from collections import deque, Counter
import numpy as np
import cv2


def _find_contours(mask):
    res = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return res[-2]          # OpenCV 3.x 回傳 3 個值、4.x 回傳 2 個值


def count_fingers(mask, min_area_ratio=0.02, max_defect_angle=90.0,
                  depth_ratio=0.45, one_finger_ratio=1.9):
    """
    輸入二值遮罩，回傳 (手指數 0~5 或 None, info)
      None 表示沒有偵測到足夠大的手部區域（UNKNOWN）
    演算法：
      1. 最大外輪廓；面積 < min_area_ratio * 影像面積 視為沒有手
      2. distanceTransform 取得掌心 center 與掌心半徑 r
      3. convexityDefects：角度 < 90°、深度 > depth_ratio*r、且位於手腕上方的凹陷 = 指縫
      4. 指縫數 n>0 → 手指 = n+1；n==0 時，若凸包最高點離掌心 > one_finger_ratio*r → 1，否則 0（握拳）
    """
    h, w = mask.shape[:2]
    info = {}
    contours = _find_contours(mask)
    if not contours:
        return None, info
    cnt = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(cnt)
    if area < min_area_ratio * h * w:
        return None, info

    hand = np.zeros((h, w), np.uint8)
    cv2.drawContours(hand, [cnt], -1, 255, -1)
    dist = cv2.distanceTransform(hand, cv2.DIST_L2, 5)
    _, r, _, center = cv2.minMaxLoc(dist)
    if r < 3:
        return None, info
    cx, cy = center

    peri = cv2.arcLength(cnt, True)
    approx = cv2.approxPolyDP(cnt, 0.004 * peri, True)
    gaps = []
    if len(approx) >= 5:
        hull_idx = cv2.convexHull(approx, returnPoints=False)
        defects = None
        if hull_idx is not None and len(hull_idx) > 3:
            try:
                defects = cv2.convexityDefects(approx, hull_idx)
            except cv2.error:
                try:   # 部分 OpenCV 版本要求 hull index 單調
                    defects = cv2.convexityDefects(approx, np.sort(hull_idx, axis=0))
                except cv2.error:
                    defects = None
        if defects is not None:
            for s, e, f, d in np.asarray(defects).reshape(-1, 4):
                start = approx[s][0]
                end = approx[e][0]
                far = approx[f][0]
                depth = d / 256.0
                a = np.hypot(*(end - start))
                b = np.hypot(*(far - start))
                c = np.hypot(*(far - end))
                if b * c == 0:
                    continue
                cosang = max(-1.0, min(1.0, (b * b + c * c - a * a) / (2 * b * c)))
                angle = math.degrees(math.acos(cosang))
                if angle < max_defect_angle and depth > depth_ratio * r and far[1] < cy + 0.5 * r:
                    gaps.append((tuple(start), tuple(end), tuple(far)))

    hull_pts = cv2.convexHull(cnt).reshape(-1, 2)
    upper = hull_pts[hull_pts[:, 1] < cy]
    reach = 0.0
    if len(upper):
        reach = float(np.max(np.hypot(upper[:, 0] - cx, upper[:, 1] - cy))) / r

    if gaps:
        fingers = min(len(gaps) + 1, 5)
    else:
        fingers = 1 if reach > one_finger_ratio else 0

    hull_area = cv2.contourArea(cv2.convexHull(cnt))
    info = {'contour': cnt, 'center': (int(cx), int(cy)), 'radius': float(r),
            'gaps': gaps, 'reach': reach, 'area': area,
            'solidity': area / hull_area if hull_area > 0 else 0.0}
    return fingers, info


class Voter(object):
    """最近 N 幀中至少 K 幀相同（且非 None）才輸出新的穩定結果"""

    def __init__(self, n=5, k=4):
        self.buf = deque(maxlen=n)
        self.k = k
        self.stable = None

    def update(self, value):
        self.buf.append(value)
        if len(self.buf) == self.buf.maxlen:
            val, cnt = Counter(self.buf).most_common(1)[0]
            if val is not None and cnt >= self.k:
                self.stable = val
        return self.stable


# ---------------------------------------------------------------- LED 對應
# thermo：0=全滅，1~4=亮前 1~4 顆，5=四顆一起閃爍
# binary：直接顯示二進位（5 = LD2+LD0）
def led_pattern(fingers, style='thermo', t=0.0):
    if fingers is None:
        return None
    if style == 'binary':
        return fingers & 0xF
    if fingers >= 5:
        return 0xF if int(t * 4) % 2 == 0 else 0x0      # 2 Hz 閃爍
    return (1 << fingers) - 1


def draw_result(frame, mask, fingers, stable, info, fps=None, mode=''):
    """把辨識結果畫在影像上（左：原圖+標註，右：遮罩）"""
    vis = frame.copy()
    if info.get('contour') is not None:
        cv2.drawContours(vis, [info['contour']], -1, (0, 255, 0), 2)
        cv2.drawContours(vis, [cv2.convexHull(info['contour'])], -1, (255, 0, 0), 1)
        cv2.circle(vis, info['center'], int(info['radius']), (0, 255, 255), 1)
        for s, e, f in info.get('gaps', []):
            cv2.circle(vis, f, 4, (0, 0, 255), -1)
    txt = 'raw=%s stable=%s' % ('-' if fingers is None else fingers,
                                '-' if stable is None else stable)
    cv2.putText(vis, txt, (5, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 2)
    if fps is not None:
        cv2.putText(vis, '%s %.1f FPS' % (mode, fps), (5, 42),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 2)
    m3 = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
    return np.hstack([vis, m3])

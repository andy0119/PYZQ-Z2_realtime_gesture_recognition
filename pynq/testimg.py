# -*- coding: utf-8 -*-
"""testimg.py -- 產生合成手勢測試影像（不需攝影機即可驗證 / 量測）"""
import numpy as np
import cv2

SKIN_BGR = (120, 150, 210)


def synthetic_hand(width=320, height=240, fingers=5, seed=0, noise=True):
    rng = np.random.RandomState(seed)
    img = rng.randint(0, 256, (height, width, 3)).astype(np.uint8) if noise \
        else np.full((height, width, 3), (60, 60, 60), np.uint8)
    img = cv2.GaussianBlur(img, (5, 5), 0)
    cx, cy = width // 2, int(height * 0.68)
    pr = int(min(width, height) * 0.16)
    cv2.circle(img, (cx, cy), pr, SKIN_BGR, -1)
    cv2.rectangle(img, (cx - int(pr * 0.7), cy), (cx + int(pr * 0.7), height - 1), SKIN_BGR, -1)  # 手腕
    fw = max(4, int(pr * 0.32))                     # 手指寬
    flen = int(pr * 1.9)                            # 手指長（由掌心起算）
    # 張開的手：拇指~小指呈扇形，依手指數取前 n 根（1 根 = 食指）
    fan = [-75, -32, -8, 14, 38]                    # 角度（0 = 正上方）
    order = {1: [2], 2: [1, 2], 3: [1, 2, 3], 4: [1, 2, 3, 4], 5: [0, 1, 2, 3, 4]}
    for i in order.get(fingers, []):
        a = np.radians(fan[i])
        x2 = int(cx + flen * np.sin(a))
        y2 = int(cy - flen * np.cos(a))
        cv2.line(img, (cx, cy), (x2, y2), SKIN_BGR, fw)
        cv2.circle(img, (x2, y2), fw // 2, SKIN_BGR, -1)
    return img

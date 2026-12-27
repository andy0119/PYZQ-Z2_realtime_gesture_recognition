# -*- coding: utf-8 -*-
"""
verify_fpga.py -- 板上硬體驗證：FPGA 輸出 vs 整數公式標準答案逐像素比對

  python3 verify_fpga.py            # 合成影像，多種尺寸與參數
  python3 verify_fpga.py --camera   # 另外抓 10 張攝影機影像比對

檢查：DMA 不會卡住（逾時會印出 DMASR）、遮罩一致、多次連續傳輸穩定。
"""
import argparse
import sys
import time

import numpy as np

from fpga_pre import SkinSegFPGA, arm_preprocess, golden_preprocess, DEFAULT_PARAMS, DEFAULT_BIT
from testimg import synthetic_hand


def compare(fpga, frame, params, tag):
    hw = fpga.process(frame)
    ref = golden_preprocess(frame, params)
    diff = int(np.count_nonzero(hw != ref))
    cv_diff = int(np.count_nonzero(hw != arm_preprocess(frame, params)))   # 僅供參考：板上 OpenCV 的捨入差異
    vals = set(np.unique(hw).tolist())
    good = diff == 0 and vals <= {0, 255}
    print('[%s] %-34s diff=%-4d skin=%-6d dma=%.2fms (OpenCV 差異 %d px, %.2f%%)'
          % ('PASS' if good else 'FAIL', tag, diff, int(np.count_nonzero(hw)),
             fpga.last_timing['dma_ms'], cv_diff, 100.0 * cv_diff / hw.size))
    return good


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--bit', default=DEFAULT_BIT)
    ap.add_argument('--camera', action='store_true')
    a = ap.parse_args()
    fpga = SkinSegFPGA(a.bit, 320, 240)
    try:
        return run(fpga, a.camera)
    finally:
        fpga.close()


def run(fpga, use_camera):
    fails = 0
    for (w, h) in ((320, 240), (640, 480), (160, 120)):
        fpga.resize(w, h)
        print('readback:', fpga.readback_params())
        for f in (0, 2, 5):
            for morph in (1, 0):
                p = dict(DEFAULT_PARAMS, morph_en=morph)
                fpga.set_params(**p)
                fails += 0 if compare(fpga, synthetic_hand(w, h, f, seed=f), p,
                                      '%dx%d fingers=%d morph=%d' % (w, h, f, morph)) else 1
        p = dict(DEFAULT_PARAMS, y_min=40, y_max=230, cr_min=140, cr_max=165, cb_min=85, cb_max=120)
        fpga.set_params(**p)
        fails += 0 if compare(fpga, synthetic_hand(w, h, 3, 7), p, '%dx%d custom thresholds' % (w, h)) else 1
        fpga.set_params(**DEFAULT_PARAMS)

    # 連續 200 次傳輸穩定性（320x240）
    fpga.resize(320, 240)
    img = synthetic_hand(320, 240, 5, 0)
    ref = golden_preprocess(img)
    t0 = time.perf_counter()
    bad = 0
    for i in range(200):
        if np.count_nonzero(fpga.process(img) != ref):
            bad += 1
    dt = (time.perf_counter() - t0) / 200 * 1e3
    print('[%s] 200 次連續傳輸，錯誤 %d 次，平均 %.2f ms/張' % ('PASS' if bad == 0 else 'FAIL', bad, dt))
    fails += 1 if bad else 0

    if use_camera:
        from pipeline import Camera
        cam = Camera(0, 320, 240)
        for i in range(10):
            fails += 0 if compare(fpga, cam.read_or_raise(), DEFAULT_PARAMS, 'camera frame %d' % i) else 1
        cam.release()

    print('\n%s' % ('ALL PASSED' if fails == 0 else '%d FAILED' % fails))
    print('DMA status:', fpga.dma_status())
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())

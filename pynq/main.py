# -*- coding: utf-8 -*-
"""
main.py -- 即時手勢辨識主程式（PYNQ-Z2，需 root：Jupyter Terminal 預設即為 root）

  python3 main.py --mode fpga              # ARM + FPGA
  python3 main.py --mode arm               # ARM Only
  python3 main.py --mode fpga --frames 300 --log run_fpga.csv --save-dir shots --save-every 30

Ctrl+C 結束；結束時 LED 全滅並釋放攝影機。
"""
import argparse
import csv
import os
import sys
import time

import cv2

from pipeline import GesturePipeline, Camera
from gesture import draw_result
from perf import CpuMonitor, StageStats
from fpga_pre import DEFAULT_BIT


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', choices=['fpga', 'arm'], default='fpga')
    ap.add_argument('--camera', type=int, default=0)
    ap.add_argument('--width', type=int, default=320)
    ap.add_argument('--height', type=int, default=240)
    ap.add_argument('--frames', type=int, default=0, help='0 = 一直執行到 Ctrl+C')
    ap.add_argument('--bit', default=DEFAULT_BIT)
    ap.add_argument('--led-style', choices=['thermo', 'binary'], default='thermo')
    ap.add_argument('--cr', type=int, nargs=2, default=[133, 173], metavar=('MIN', 'MAX'))
    ap.add_argument('--cb', type=int, nargs=2, default=[77, 127], metavar=('MIN', 'MAX'))
    ap.add_argument('--y', type=int, nargs=2, default=[0, 255], metavar=('MIN', 'MAX'))
    ap.add_argument('--no-morph', action='store_true', help='關閉 3x3 opening')
    ap.add_argument('--log', default='', help='逐幀紀錄 CSV 檔名')
    ap.add_argument('--save-dir', default='', help='存辨識畫面 JPG 的資料夾')
    ap.add_argument('--save-every', type=int, default=30)
    a = ap.parse_args()
    if a.save_every < 1:
        ap.error('--save-every 必須 >= 1')
    return a


def main():
    a = parse_args()
    params = {'y_min': a.y[0], 'y_max': a.y[1], 'cr_min': a.cr[0], 'cr_max': a.cr[1],
              'cb_min': a.cb[0], 'cb_max': a.cb[1], 'morph_en': 0 if a.no_morph else 1}
    pipe = GesturePipeline(a.mode, a.width, a.height, params, a.bit, a.led_style)
    cam = logf = writer = cpu = None
    stats = StageStats()
    n = 0
    try:        # 從這裡開始任何失敗（例如沒插攝影機）都會釋放 DMA 緩衝區
        cam = Camera(a.camera, a.width, a.height)
        print('Camera native size %dx%d, processing %dx%d, mode=%s'
              % (cam.native[0], cam.native[1], a.width, a.height, a.mode))
        if a.save_dir:
            os.makedirs(a.save_dir, exist_ok=True)
        if a.log:
            logf = open(a.log, 'w', newline='')
            writer = csv.writer(logf)
            writer.writerow(['frame', 'time', 'mode', 'fingers', 'stable', 'led',
                             'cap_ms', 'pre_ms', 'dma_ms', 'post_ms', 'total_ms'])

        cpu = CpuMonitor()
        t_report = time.monotonic()
        n_report = 0
        while a.frames == 0 or n < a.frames:
            t0 = time.perf_counter()
            frame = cam.read()
            if frame is None:
                print('攝影機讀取失敗，LED 維持原狀態，重試…')
                time.sleep(0.1)
                continue
            t1 = time.perf_counter()
            res = pipe.step(frame)
            t2 = time.perf_counter()
            cap_ms, total_ms = (t1 - t0) * 1e3, (t2 - t0) * 1e3
            stats.add(cap_ms=cap_ms, pre_ms=res.get('pre_ms'), dma_ms=res.get('dma_ms'),
                      post_ms=res['post_ms'], total_ms=total_ms)
            if writer:
                writer.writerow([n, '%.3f' % time.time(), a.mode, res['fingers'], res['stable'],
                                 res['led'], '%.2f' % cap_ms, '%.2f' % res.get('pre_ms', 0),
                                 '%.2f' % res.get('dma_ms', 0), '%.2f' % res['post_ms'],
                                 '%.2f' % total_ms])
            if a.save_dir and n % a.save_every == 0:
                vis = draw_result(frame, res['mask'], res['fingers'], res['stable'], res['info'])
                cv2.imwrite(os.path.join(a.save_dir, '%s_%05d.jpg' % (a.mode, n)), vis)
            n += 1
            n_report += 1
            now = time.monotonic()
            if now - t_report >= 1.0:
                fps = n_report / (now - t_report)
                print('[%s] FPS=%5.1f  fingers=%s stable=%s LED=%s  pre=%.2fms post=%.2fms total=%.2fms'
                      % (a.mode, fps, res['fingers'], res['stable'], format(res['led'], '04b'),
                         stats.mean('pre_ms'), stats.mean('post_ms'), stats.mean('total_ms')))
                t_report, n_report = now, 0
    except KeyboardInterrupt:
        pass
    finally:
        c = cpu.stop() if cpu else None
        if cam:
            cam.release()
        pipe.close()
        if logf:
            logf.close()
        if n:
            print('\n==== Summary (%s, %d frames) ====' % (a.mode, n))
            print('Average FPS        : %.2f' % (n / c['wall_s']))
            for k, v in sorted(stats.summary().items()):
                print('%-18s : mean %.2f ms  p50 %.2f  p95 %.2f' % (k, v['mean'], v['p50'], v['p95']))
            if c['system_cpu_pct'] is not None:
                print('System CPU usage   : %.1f %%' % c['system_cpu_pct'])
            print('Process CPU usage  : %.1f %% (of all cores)' % c['process_cpu_pct'])


if __name__ == '__main__':
    sys.exit(main())

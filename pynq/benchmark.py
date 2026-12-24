# -*- coding: utf-8 -*-
"""
benchmark.py -- ARM Only vs ARM + FPGA 效能比較

  python3 benchmark.py                      # 先錄 N 張攝影機影像，兩種模式處理同一批影像
  python3 benchmark.py --synthetic          # 不用攝影機，用合成影像
  python3 benchmark.py --live               # 另外量測含攝影機擷取的即時 FPS
  python3 benchmark.py --sizes 320x240 640x480

輸出：終端機表格、benchmark_results.csv、benchmark_results.md（可直接貼進報告）
"""
import argparse
import csv
import os
import time

from pipeline import GesturePipeline, Camera
from perf import CpuMonitor, StageStats, parse_utilization, format_utilization
from testimg import synthetic_hand
from fpga_pre import DEFAULT_BIT

HERE = os.path.dirname(os.path.abspath(__file__))


def run_offline(pipe, frames, repeat):
    stats = StageStats()
    cpu = CpuMonitor()
    n = 0
    for _ in range(repeat):
        for f in frames:
            t0 = time.perf_counter()
            r = pipe.step(f)
            stats.add(pre_ms=r.get('pre_ms'), dma_ms=r.get('dma_ms'),
                      copy_ms=(r.get('copy_in_ms', 0) + r.get('copy_out_ms', 0)) if 'dma_ms' in r else None,
                      post_ms=r['post_ms'], proc_ms=(time.perf_counter() - t0) * 1e3)
            n += 1
    c = cpu.stop()
    return stats, c, n


def run_live(pipe, cam, nframes):
    stats = StageStats()
    for _ in range(10):
        pipe.step(cam.read_or_raise())   # 暖機
    cpu = CpuMonitor()
    for _ in range(nframes):
        t0 = time.perf_counter()
        f = cam.read_or_raise()
        t1 = time.perf_counter()
        r = pipe.step(f)
        stats.add(cap_ms=(t1 - t0) * 1e3, pre_ms=r.get('pre_ms'), dma_ms=r.get('dma_ms'),
                  post_ms=r['post_ms'], total_ms=(time.perf_counter() - t0) * 1e3)
    return stats, cpu.stop(), nframes


def fmt(v):
    return '-' if v is None else '%.2f' % v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--bit', default=DEFAULT_BIT)
    ap.add_argument('--frames', type=int, default=60, help='錄製/合成的影像張數')
    ap.add_argument('--repeat', type=int, default=3)
    ap.add_argument('--synthetic', action='store_true')
    ap.add_argument('--live', action='store_true')
    ap.add_argument('--live-frames', type=int, default=200)
    ap.add_argument('--sizes', nargs='+', default=['320x240', '640x480'])
    a = ap.parse_args()

    rows = []
    pipe = cam = None
    try:
        for size in a.sizes:
            w, h = [int(x) for x in size.lower().split('x')]
            if pipe is None:
                pipe = GesturePipeline('fpga', w, h, bitfile=a.bit)
            else:
                pipe.fpga.resize(w, h)
                pipe.width, pipe.height = w, h

            if a.synthetic:
                frames = [synthetic_hand(w, h, i % 6, seed=i) for i in range(a.frames)]
                src = 'synthetic'
            else:
                cam = Camera(0, w, h)
                print('錄製 %d 張 %dx%d 影像（請把手放在鏡頭前並變換手勢）…' % (a.frames, w, h))
                frames = [cam.read_or_raise() for _ in range(a.frames)]
                src = 'camera'

            for mode in ('arm', 'fpga'):
                pipe.set_mode(mode)
                pipe.step(frames[0])       # 暖機
                st, c, n = run_offline(pipe, frames, a.repeat)
                fps = n / c['wall_s']
                row = {'size': size, 'source': src, 'test': 'offline', 'mode': mode, 'frames': n,
                       'fps': fps, 'pre_ms': st.mean('pre_ms'), 'dma_ms': st.mean('dma_ms'),
                       'copy_ms': st.mean('copy_ms'), 'post_ms': st.mean('post_ms'),
                       'proc_ms': st.mean('proc_ms'), 'cap_ms': None, 'total_ms': st.mean('proc_ms'),
                       'sys_cpu': c['system_cpu_pct'], 'proc_cpu': c['process_cpu_pct']}
                rows.append(row)
                print('[%s %s offline] FPS=%.1f pre=%s dma=%s post=%s CPU(sys)=%s%%'
                      % (size, mode, fps, fmt(row['pre_ms']), fmt(row['dma_ms']), fmt(row['post_ms']),
                         fmt(row['sys_cpu'])))
                if a.live and cam is not None:
                    pipe.set_mode(mode)
                    st, c, n = run_live(pipe, cam, a.live_frames)
                    row = {'size': size, 'source': 'camera', 'test': 'live', 'mode': mode, 'frames': n,
                           'fps': n / c['wall_s'], 'pre_ms': st.mean('pre_ms'), 'dma_ms': st.mean('dma_ms'),
                           'copy_ms': None, 'post_ms': st.mean('post_ms'), 'proc_ms': None,
                           'cap_ms': st.mean('cap_ms'), 'total_ms': st.mean('total_ms'),
                           'sys_cpu': c['system_cpu_pct'], 'proc_cpu': c['process_cpu_pct']}
                    rows.append(row)
                    print('[%s %s live   ] FPS=%.1f cap=%s total=%s CPU(sys)=%s%%'
                          % (size, mode, row['fps'], fmt(row['cap_ms']), fmt(row['total_ms']), fmt(row['sys_cpu'])))
            if cam:
                cam.release()
                cam = None
    finally:        # 中途失敗也要釋放攝影機與 DMA 緩衝區
        if cam:
            cam.release()
        if pipe:
            pipe.close()

    keys = ['size', 'source', 'test', 'mode', 'frames', 'fps', 'cap_ms', 'pre_ms', 'dma_ms',
            'copy_ms', 'post_ms', 'total_ms', 'sys_cpu', 'proc_cpu']
    with open('benchmark_results.csv', 'w', newline='') as f:
        wr = csv.DictWriter(f, fieldnames=keys, extrasaction='ignore')
        wr.writeheader()
        wr.writerows(rows)

    util = parse_utilization(os.path.join(os.path.dirname(a.bit), 'reports'))
    md = ['| 尺寸 | 測試 | 模式 | FPS | 擷取 ms | 前處理 ms | DMA ms | 後處理 ms | 總延遲 ms | 系統 CPU % | 程序 CPU % |',
          '|---|---|---|---|---|---|---|---|---|---|---|']
    for r in rows:
        md.append('| %s | %s | %s | %.1f | %s | %s | %s | %s | %s | %s | %s |' % (
            r['size'], r['test'], 'ARM Only' if r['mode'] == 'arm' else 'ARM+FPGA', r['fps'],
            fmt(r['cap_ms']), fmt(r['pre_ms']), fmt(r['dma_ms']), fmt(r['post_ms']),
            fmt(r['total_ms']), fmt(r['sys_cpu']), fmt(r['proc_cpu'])))
    md += ['', '說明：前處理 ms 在 ARM+FPGA 模式 = 複製到 DMA 緩衝區 + DMA/PL 運算 + 取回；'
           'DMA ms 為啟動 DMA 到兩個通道都完成的時間（含 PL 運算）。', '',
           'FPGA 資源使用量（Vivado post-implementation）：', '```', format_utilization(util), '```']
    with open('benchmark_results.md', 'w', encoding='utf-8') as f:
        f.write('\n'.join(md) + '\n')
    print('\n' + '\n'.join(md))
    print('\n已輸出 benchmark_results.csv / benchmark_results.md')


if __name__ == '__main__':
    main()

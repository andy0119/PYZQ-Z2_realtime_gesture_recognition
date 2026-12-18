# -*- coding: utf-8 -*-
"""perf.py -- CPU 使用率、分段計時統計、Vivado 資源報告解析"""
import os
import re
import time


class CpuMonitor(object):
    """以 /proc/stat 計算整體 CPU 使用率，os.times() 計算本程序 CPU 時間"""

    def __init__(self):
        self.start()

    @staticmethod
    def _read_stat():
        try:
            with open('/proc/stat') as f:
                vals = [int(x) for x in f.readline().split()[1:]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            return sum(vals), idle
        except IOError:
            return None, None

    def start(self):
        self.t0 = time.time()
        self.tot0, self.idle0 = self._read_stat()
        tm = os.times()
        self.proc0 = tm[0] + tm[1]

    def stop(self):
        wall = time.time() - self.t0
        tot1, idle1 = self._read_stat()
        tm = os.times()
        proc = tm[0] + tm[1] - self.proc0
        sys_pct = None
        if tot1 is not None and tot1 > self.tot0:
            sys_pct = 100.0 * (1.0 - float(idle1 - self.idle0) / (tot1 - self.tot0))
        ncpu = os.cpu_count() or 1
        return {'wall_s': wall,
                'system_cpu_pct': sys_pct,                                   # 全部核心平均
                'process_cpu_pct': 100.0 * proc / wall / ncpu if wall else 0,  # 本程序佔全部核心
                'process_cpu_core_pct': 100.0 * proc / wall if wall else 0}    # 本程序（單核 100%）


class StageStats(object):
    def __init__(self):
        self.data = {}

    def add(self, **kw):
        for k, v in kw.items():
            if v is None:
                continue
            self.data.setdefault(k, []).append(float(v))

    def mean(self, k):
        v = self.data.get(k)
        return sum(v) / len(v) if v else None

    def summary(self):
        out = {}
        for k, v in self.data.items():
            s = sorted(v)
            out[k] = {'mean': sum(v) / len(v), 'p50': s[len(s) // 2],
                      'p95': s[min(len(s) - 1, int(len(s) * 0.95))], 'n': len(v)}
        return out

    def reset(self):
        self.data = {}


# ---------------------------------------------------------------- Vivado 報告
def parse_utilization(report_dir):
    """
    解析 overlay/reports/utilization.rpt 與 utilization_hier.rpt
    回傳 {'total': {...}, 'skin_seg_0': {...}, 'axi_dma_0': {...}}
    BRAM 以 36Kb tile 計（RAMB18 算 0.5）
    """
    result = {}
    flat = os.path.join(report_dir, 'utilization.rpt')
    if os.path.exists(flat):
        txt = open(flat).read()
        tot = {}
        for key, pat in (('LUT', r'\|\s*Slice LUTs\*?\s*\|\s*([\d.]+)\s*\|\s*\d+\s*\|\s*(?:\d+\s*\|\s*)?(\d+)\s*\|\s*([\d.<]+)'),
                         ('FF', r'\|\s*Slice Registers\s*\|\s*([\d.]+)\s*\|\s*\d+\s*\|\s*(?:\d+\s*\|\s*)?(\d+)\s*\|\s*([\d.<]+)'),
                         ('BRAM', r'\|\s*Block RAM Tile\s*\|\s*([\d.]+)\s*\|\s*\d+\s*\|\s*(?:\d+\s*\|\s*)?(\d+)\s*\|\s*([\d.<]+)'),
                         ('DSP', r'\|\s*DSPs\s*\|\s*([\d.]+)\s*\|\s*\d+\s*\|\s*(?:\d+\s*\|\s*)?(\d+)\s*\|\s*([\d.<]+)')):
            m = re.search(pat, txt)
            if m:
                tot[key] = {'used': float(m.group(1)), 'avail': int(m.group(2)), 'pct': m.group(3)}
        result['total'] = tot

    hier = os.path.join(report_dir, 'utilization_hier.rpt')
    if os.path.exists(hier):
        header = None
        for line in open(hier):
            if not line.startswith('|'):
                continue
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if cells and cells[0] == 'Instance':
                header = cells
                continue
            if header is None or len(cells) != len(header):
                continue
            inst = cells[0]
            for want in ('skin_seg_0', 'axi_dma_0', 'axi_gpio_0', 'gesture_wrapper'):
                if inst == want or inst.endswith('/' + want):
                    row = dict(zip(header, cells))

                    def num(k):
                        try:
                            return float(row.get(k, '0'))
                        except ValueError:
                            return 0.0
                    result[want] = {'LUT': num('Total LUTs'), 'FF': num('FFs'),
                                    'BRAM': num('RAMB36') + 0.5 * num('RAMB18'),
                                    'DSP': num('DSP48 Blocks') or num('DSP Blocks')}
    return result


def format_utilization(u):
    lines = []
    if u.get('total'):
        lines.append('整體 (PL 全部)：')
        for k in ('LUT', 'FF', 'BRAM', 'DSP'):
            if k in u['total']:
                d = u['total'][k]
                lines.append('  %-5s %8.1f / %-6d (%s%%)' % (k, d['used'], d['avail'], d['pct']))
    for inst in ('skin_seg_0', 'axi_dma_0', 'axi_gpio_0'):
        if inst in u:
            d = u[inst]
            lines.append('  %-11s LUT=%-6d FF=%-6d BRAM=%-4.1f DSP=%d'
                         % (inst, d['LUT'], d['FF'], d['BRAM'], d['DSP']))
    return '\n'.join(lines) if lines else '（找不到 overlay/reports/utilization*.rpt）'

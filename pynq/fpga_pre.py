# -*- coding: utf-8 -*-
"""
fpga_pre.py -- PL 影像前處理驅動（PYNQ 2.6 / Python 3.6）

  SkinSegFPGA : 載入 gesture.bit，透過 AXI DMA 把 BGR 影像送進 HLS IP，收回二值遮罩
  arm_preprocess : 與 FPGA 完全相同演算法的 OpenCV 版本（ARM Only 模式 / 驗證用）
  LedGPIO     : 透過 PL 內的 AXI GPIO 控制 LD0~LD3

資料流： numpy(H,W,3,uint8) -> in_buf(CMA) -> DMA MM2S -> skin_seg -> DMA S2MM -> out_buf(H,W,uint8)
"""
import os
import time
import numpy as np
import cv2

DEFAULT_PARAMS = {
    'y_min': 0, 'y_max': 255,
    'cr_min': 133, 'cr_max': 173,
    'cb_min': 77, 'cb_max': 127,
    'morph_en': 1,
}

# HLS 2020.2 s_axilite 預設位址（依 skin_seg() 參數順序）。
# 程式會優先使用 .hwh 中記錄的位址，找不到才用這張表。
# 可對照 build/hls/skin_seg_prj/solution1/impl/misc/drivers/skin_seg_v1_0/src/xskin_seg_hw.h
FALLBACK_REGS = {
    'CTRL': 0x00, 'rows': 0x10, 'cols': 0x18,
    'y_min': 0x20, 'y_max': 0x28, 'cr_min': 0x30, 'cr_max': 0x38,
    'cb_min': 0x40, 'cb_max': 0x48, 'morph_en': 0x50,
}

MAX_W, MAX_H = 640, 480
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_BIT = os.path.join(HERE, 'overlay', 'gesture.bit')
if not os.path.exists(DEFAULT_BIT):
    DEFAULT_BIT = os.path.join(HERE, '..', 'overlay', 'gesture.bit')


# --------------------------------------------------------------------------- ARM
_KERNEL3 = np.ones((3, 3), np.uint8)


def arm_preprocess(frame, params=None):
    """ARM Only 前處理：BGR->YCrCb->inRange->3x3 opening（與 PL 相同演算法）。

    注意：板上 OpenCV 3.4.3 的 Cr/Cb 捨入方式與新版不同（最多差 1），
    因此遮罩邊緣會有少量像素與 PL 不同；驗證 PL 請用 golden_preprocess。"""
    p = dict(DEFAULT_PARAMS)
    if params:
        p.update(params)
    ycc = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
    mask = cv2.inRange(ycc, (p['y_min'], p['cr_min'], p['cb_min']),
                       (p['y_max'], p['cr_max'], p['cb_max']))
    if p['morph_en']:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _KERNEL3)
    return mask


def golden_preprocess(frame, params=None):
    """與 HLS IP 相同的 14-bit 整數公式（NumPy），用來驗證 PL 輸出，速度慢，不用於即時"""
    p = dict(DEFAULT_PARAMS)
    if params:
        p.update(params)
    b, g, r = [frame[..., i].astype(np.int32) for i in range(3)]
    y = (b * 1868 + g * 9617 + r * 4899 + 8192) >> 14
    cr = np.clip(((r - y) * 11682 + (128 << 14) + 8192) >> 14, 0, 255)
    cb = np.clip(((b - y) * 9241 + (128 << 14) + 8192) >> 14, 0, 255)
    mask = ((y >= p['y_min']) & (y <= p['y_max']) & (cr >= p['cr_min']) & (cr <= p['cr_max']) &
            (cb >= p['cb_min']) & (cb <= p['cb_max'])).astype(np.uint8) * 255
    if p['morph_en']:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _KERNEL3)
    return mask


# --------------------------------------------------------------------------- 工具
def _allocate(shape, dtype):
    """pynq.allocate：優先使用 cacheable 緩衝區（ARM 讀寫較快），搭配 flush/invalidate"""
    from pynq import allocate
    try:
        return allocate(shape=shape, dtype=dtype, cacheable=1)
    except TypeError:
        return allocate(shape=shape, dtype=dtype)


def _invalidate(buf):
    if hasattr(buf, 'invalidate'):
        buf.invalidate()


def _find_ip(overlay, keyword, exclude=()):
    for name in overlay.ip_dict:
        if keyword in name and not any(e in name for e in exclude):
            return name
    raise RuntimeError('overlay 裡找不到 IP: %s，現有: %s' % (keyword, list(overlay.ip_dict)))


class DMATimeout(RuntimeError):
    pass


class DMAError(RuntimeError):
    pass


def _check_size(width, height):
    if width <= 0 or height <= 0 or width > MAX_W or height > MAX_H or (width * height) % 4:
        raise ValueError('影像尺寸需 <= %dx%d 且像素數為 4 的倍數' % (MAX_W, MAX_H))


# --------------------------------------------------------------------------- FPGA
class SkinSegFPGA(object):
    def __init__(self, bitfile=DEFAULT_BIT, width=320, height=240, params=None,
                 download=True, timeout=1.0, verbose=True):
        from pynq import Overlay
        _check_size(width, height)
        self.in_buf = self.out_buf = None
        self._busy = False          # True = DMA 可能仍在存取緩衝區
        if not os.path.exists(bitfile):
            raise IOError('找不到 %s' % bitfile)
        hwh = os.path.splitext(bitfile)[0] + '.hwh'
        if not os.path.exists(hwh):
            raise IOError('找不到 %s（.bit 與 .hwh 必須同名同目錄）' % hwh)

        t0 = time.perf_counter()
        self.overlay = Overlay(bitfile, download=download)
        self.load_time = time.perf_counter() - t0
        self.verbose = verbose
        self.timeout = timeout

        self.hls_name = _find_ip(self.overlay, 'skin_seg')
        self.dma_name = _find_ip(self.overlay, 'axi_dma')
        self.gpio_name = _find_ip(self.overlay, 'axi_gpio')
        self.hls = getattr(self.overlay, self.hls_name)
        self.dma = getattr(self.overlay, self.dma_name)
        self.regs = self._resolve_regs()

        self.width, self.height = width, height
        self.in_buf = _allocate((height, width, 3), np.uint8)
        self.out_buf = _allocate((height, width), np.uint8)
        self.params = dict(DEFAULT_PARAMS)
        if params:
            self.params.update(params)
        self._write_params()
        self.last_timing = {}
        if verbose:
            print('[FPGA] overlay loaded in %.2fs, IP=%s DMA=%s GPIO=%s'
                  % (self.load_time, self.hls_name, self.dma_name, self.gpio_name))
            print('[FPGA] register offsets: %s' % ', '.join(
                '%s=0x%02X' % (k, v) for k, v in sorted(self.regs.items(), key=lambda x: x[1])))

    # ---- 暫存器位址：先從 hwh 取得，失敗用預設表
    def _resolve_regs(self):
        regs = dict(FALLBACK_REGS)
        info = self.overlay.ip_dict.get(self.hls_name, {})
        hwh_regs = info.get('registers', {}) or {}
        found = 0
        for key in list(regs):
            for cand in (key, key.upper(), key.lower()):
                if cand in hwh_regs and 'address_offset' in hwh_regs[cand]:
                    regs[key] = int(hwh_regs[cand]['address_offset'])
                    found += 1
                    break
        if self.verbose and found < len(regs) - 1:
            print('[FPGA] 注意：hwh 只找到 %d 個暫存器，其餘使用預設位址表' % found)
        return regs

    def _write_params(self):
        self.hls.write(self.regs['rows'], self.height)
        self.hls.write(self.regs['cols'], self.width)
        for k in ('y_min', 'y_max', 'cr_min', 'cr_max', 'cb_min', 'cb_max', 'morph_en'):
            self.hls.write(self.regs[k], int(self.params[k]))

    def set_params(self, **kw):
        self.params.update(kw)
        self._write_params()

    def readback_params(self):
        return dict((k, self.hls.read(self.regs[k])) for k in
                    ('rows', 'cols', 'y_min', 'y_max', 'cr_min', 'cr_max', 'cb_min', 'cb_max', 'morph_en'))

    # ---- DMA 狀態
    def dma_status(self):
        def dec(sr):
            flags = []
            for bit, name in ((0, 'Halted'), (1, 'Idle'), (4, 'DMAIntErr'), (5, 'DMASlvErr'),
                              (6, 'DMADecErr'), (12, 'IOC_Irq'), (14, 'Err_Irq')):
                if sr & (1 << bit):
                    flags.append(name)
            return '0x%08X %s' % (sr, flags)
        mm = self.dma.mmio
        return {'MM2S_DMASR': dec(mm.read(0x04)), 'S2MM_DMASR': dec(mm.read(0x34)),
                'HLS_CTRL': '0x%X' % self.hls.read(self.regs['CTRL'])}

    def _wait(self, sr_offset, name):
        """等待通道完成；每輪只讀一次 DMASR，同時檢查 idle 與錯誤旗標"""
        read = self.dma.mmio.read
        deadline = time.perf_counter() + self.timeout
        while True:
            sr = read(sr_offset)
            if sr & 0x70:           # DMAIntErr / DMASlvErr / DMADecErr：通道已停，不必等到逾時
                raise DMAError('DMA %s 錯誤，狀態：%s' % (name, self.dma_status()))
            if sr & 0x02:
                return
            if time.perf_counter() > deadline:
                raise DMATimeout('DMA %s timeout，狀態：%s' % (name, self.dma_status()))

    def reset_dma(self):
        """DMA 卡住後重新初始化（寫 DMACR.Reset）"""
        self.dma.mmio.write(0x00, 0x4)
        self.dma.mmio.write(0x30, 0x4)
        time.sleep(0.01)
        self.dma.sendchannel.start()
        self.dma.recvchannel.start()

    def _quiesce(self):
        """釋放緩衝區前確保 DMA 已停止，否則 S2MM 會寫進已歸還給系統的記憶體。
        （處理途中按 Ctrl+C、DMA 逾時或錯誤都會走到這裡）"""
        if not self._busy:
            return
        try:
            self._wait(0x04, 'MM2S')
            self._wait(0x34, 'S2MM')
        except (DMATimeout, DMAError):
            self.reset_dma()
        self._busy = False

    # ---- 單張影像處理
    def process(self, frame):
        """frame: (H,W,3) uint8 BGR；回傳 (H,W) uint8 遮罩（0/255）"""
        if self.in_buf is None:     # freebuffer 後再存取會直接 segfault
            raise RuntimeError('SkinSegFPGA 已 close()，請重新建立')
        t0 = time.perf_counter()
        if frame.shape != self.in_buf.shape:
            frame = cv2.resize(frame, (self.width, self.height))
        np.copyto(self.in_buf, frame)   # flush 由 sendchannel.transfer() 執行，不需重複
        t1 = time.perf_counter()

        ctrl = self.hls.read(self.regs['CTRL'])
        if not (ctrl & 0x4):   # ap_idle
            raise RuntimeError('HLS IP 不在 idle 狀態（CTRL=0x%X），上一張影像未完成，'
                               '請重新載入 overlay' % ctrl)
        self._busy = True
        self.hls.write(self.regs['CTRL'], 0x1)            # ap_start
        self.dma.recvchannel.transfer(self.out_buf)
        self.dma.sendchannel.transfer(self.in_buf)
        self._wait(0x04, 'MM2S')
        self._wait(0x34, 'S2MM')
        self._busy = False
        t2 = time.perf_counter()

        _invalidate(self.out_buf)
        mask = np.array(self.out_buf, copy=True)
        t3 = time.perf_counter()
        self.last_timing = {'copy_in_ms': (t1 - t0) * 1e3, 'dma_ms': (t2 - t1) * 1e3,
                            'copy_out_ms': (t3 - t2) * 1e3, 'pre_ms': (t3 - t0) * 1e3}
        return mask

    def resize(self, width, height):
        """改變處理尺寸（重新配置 DMA 緩衝區，不重新下載 bitstream）"""
        _check_size(width, height)
        self.close()
        self.width, self.height = width, height
        self.in_buf = _allocate((height, width, 3), np.uint8)
        self.out_buf = _allocate((height, width), np.uint8)
        self._write_params()

    def close(self):
        """停止 DMA 並釋放緩衝區；可重複呼叫"""
        self._quiesce()
        bufs, self.in_buf, self.out_buf = (self.in_buf, self.out_buf), None, None
        for b in bufs:
            if b is not None:
                b.freebuffer()


# --------------------------------------------------------------------------- LED
class LedGPIO(object):
    """AXI GPIO（C_ALL_OUTPUTS=1，4 bit）直接寫 GPIO_DATA (0x0)"""

    def __init__(self, overlay):
        name = _find_ip(overlay, 'axi_gpio')
        self.ip = getattr(overlay, name)
        self.mmio = self.ip.mmio
        self.value = 0
        self.write(0)

    def write(self, value):
        self.value = int(value) & 0xF
        self.mmio.write(0x0, self.value)

    def off(self):
        self.write(0)


class DummyLed(object):
    """沒有 overlay 時（例如在 PC 上測試演算法）使用"""

    def __init__(self, *a, **k):
        self.value = 0

    def write(self, value):
        self.value = int(value) & 0xF

    def off(self):
        self.write(0)

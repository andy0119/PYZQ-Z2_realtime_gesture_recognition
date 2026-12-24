# -*- coding: utf-8 -*-
"""
pipeline.py -- 整合：攝影機 → 前處理（ARM 或 FPGA）→ 手勢辨識 → 投票 → LED

    from pipeline import GesturePipeline, Camera
    pipe = GesturePipeline(mode='fpga')        # 或 'arm'
    cam = Camera(0, 320, 240)
    frame = cam.read()
    result = pipe.step(frame)                  # dict：fingers / stable / led / 計時
"""
import time
import cv2

from fpga_pre import SkinSegFPGA, arm_preprocess, LedGPIO, DummyLed, DEFAULT_PARAMS, DEFAULT_BIT
from gesture import count_fingers, Voter, led_pattern


class Camera(object):
    def __init__(self, index=0, width=320, height=240):
        self.cap = cv2.VideoCapture(index)
        if not self.cap.isOpened():
            raise IOError('無法開啟攝影機 /dev/video%d（請確認 USB 攝影機已插上，且沒有其他程式/notebook 佔用）' % index)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.width, self.height = width, height
        for _ in range(5):          # 丟掉前幾張（自動曝光尚未穩定）
            self.cap.read()
        ok, f = self.cap.read()
        if not ok:
            self.cap.release()      # 不釋放的話 notebook 重跑時鏡頭仍被佔用
            raise IOError('攝影機讀取失敗')
        self.native = (f.shape[1], f.shape[0])

    def read(self):
        ok, f = self.cap.read()
        if not ok:
            return None
        if f.shape[1] != self.width or f.shape[0] != self.height:
            f = cv2.resize(f, (self.width, self.height), interpolation=cv2.INTER_AREA)
        return f

    def read_or_raise(self, retries=30, delay=0.1):
        """讀取一張影像；連續失敗 retries 次（例如鏡頭被拔掉）則丟出 IOError，避免無窮迴圈"""
        for _ in range(retries):
            f = self.read()
            if f is not None:
                return f
            time.sleep(delay)
        raise IOError('攝影機連續 %d 次讀取失敗，請檢查連線' % retries)

    def release(self):
        self.cap.release()


class GesturePipeline(object):
    def __init__(self, mode='fpga', width=320, height=240, params=None,
                 bitfile=DEFAULT_BIT, led_style='thermo', use_led=True,
                 fpga=None, verbose=True):
        """
        mode='fpga'：PL 做前處理；mode='arm'：OpenCV 做前處理
        兩種模式都會載入 overlay（LED 由 PL 內的 AXI GPIO 控制），確保比較條件一致。
        可傳入已建立的 SkinSegFPGA（fpga=...）避免重複下載 bitstream。
        """
        if mode not in ('fpga', 'arm'):
            raise ValueError("mode 必須是 'fpga' 或 'arm'")
        self.mode = mode
        self.params = dict(DEFAULT_PARAMS)
        if params:
            self.params.update(params)
        self.width, self.height = width, height
        self.led_style = led_style
        self.voter = Voter(5, 4)
        self.led_value = 0

        self.fpga = fpga
        if self.fpga is None and (mode == 'fpga' or use_led):
            self.fpga = SkinSegFPGA(bitfile, width, height, self.params, verbose=verbose)
        if self.fpga is not None:
            self.fpga.set_params(**self.params)
        self.led = LedGPIO(self.fpga.overlay) if (use_led and self.fpga) else DummyLed()

    def set_mode(self, mode):
        if mode not in ('fpga', 'arm'):
            raise ValueError("mode 必須是 'fpga' 或 'arm'")
        if mode == 'fpga' and self.fpga is None:
            raise ValueError('建立時未載入 overlay，無法切換到 fpga 模式')
        self.mode = mode
        self.voter = Voter(5, 4)

    def set_params(self, **kw):
        self.params.update(kw)
        if self.fpga is not None:
            self.fpga.set_params(**kw)

    def preprocess(self, frame):
        if self.mode == 'fpga':
            mask = self.fpga.process(frame)
            return mask, dict(self.fpga.last_timing)
        t0 = time.perf_counter()
        mask = arm_preprocess(frame, self.params)
        return mask, {'pre_ms': (time.perf_counter() - t0) * 1e3}

    def step(self, frame):
        t0 = time.perf_counter()
        mask, tim = self.preprocess(frame)
        t1 = time.perf_counter()
        fingers, info = count_fingers(mask)
        t2 = time.perf_counter()
        stable = self.voter.update(fingers)
        pat = led_pattern(stable, self.led_style, time.monotonic())
        if pat is not None and pat != self.led_value:   # UNKNOWN 維持前一狀態
            self.led.write(pat)
            self.led_value = pat
        t3 = time.perf_counter()
        res = {'mask': mask, 'fingers': fingers, 'stable': stable, 'info': info,
               'led': self.led_value, 'post_ms': (t2 - t1) * 1e3, 'led_ms': (t3 - t2) * 1e3,
               'proc_ms': (t3 - t0) * 1e3}
        res.update(tim)
        return res

    def close(self):
        try:
            self.led.off()
        except Exception:
            pass
        if self.fpga is not None:
            self.fpga.close()

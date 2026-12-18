# -*- coding: utf-8 -*-
"""
check_env.py -- 在 PYNQ-Z2 上先做相容性檢查（不燒錄 bitstream、不改系統）

  python3 check_env.py
檢查項目：Python / PYNQ / OpenCV / NumPy 版本、.bit/.hwh 是否存在、
hwh 是否能被 PYNQ 2.6 解析（Overlay(download=False)）、IP 與暫存器、攝影機。
"""
import os
import sys
import platform

from fpga_pre import DEFAULT_BIT

ok = True


def item(name, good, msg=''):
    global ok
    ok = ok and good
    print('[%s] %-28s %s' % ('OK ' if good else 'NG ', name, msg))


print('Python  :', sys.version.split()[0], platform.machine())
try:
    import pynq
    v = getattr(pynq, '__version__', '?')
    item('pynq import', True, v)
    if not str(v).startswith('2.6'):
        print('      注意：此專案針對 PYNQ 2.6.0 撰寫，目前為 %s' % v)
except Exception as e:
    item('pynq import', False, repr(e))
try:
    import cv2
    item('OpenCV', True, cv2.__version__)
except Exception as e:
    item('OpenCV', False, repr(e))
import numpy
item('NumPy', True, numpy.__version__)

item('root 權限', os.geteuid() == 0, '' if os.geteuid() == 0 else '請用 sudo 或在 Jupyter 執行')

bit = DEFAULT_BIT
hwh = os.path.splitext(bit)[0] + '.hwh'
item('gesture.bit', os.path.exists(bit), os.path.abspath(bit))
item('gesture.hwh', os.path.exists(hwh), os.path.abspath(hwh))

if os.path.exists(bit) and os.path.exists(hwh):
    try:
        from pynq import Overlay
        ol = Overlay(bit, download=False)   # 只解析 hwh，不燒錄
        names = list(ol.ip_dict.keys())
        item('hwh 解析 (PYNQ 2.6 vs Vivado 2020.2)', True, '')
        for want in ('skin_seg', 'axi_dma', 'axi_gpio'):
            hit = [n for n in names if want in n]
            item('IP %s' % want, bool(hit),
                 '%s @ 0x%X' % (hit[0], ol.ip_dict[hit[0]]['phys_addr']) if hit else str(names))
        hit = [n for n in names if 'skin_seg' in n]
        if hit:
            regs = ol.ip_dict[hit[0]].get('registers', {}) or {}
            print('      skin_seg registers in hwh:',
                  ', '.join('%s@0x%X' % (k, int(v['address_offset'])) for k, v in
                            sorted(regs.items(), key=lambda x: int(x[1]['address_offset']))) or '(無)')
        dma = [n for n in names if 'axi_dma' in n]
        if dma:
            p = ol.ip_dict[dma[0]].get('parameters', {})
            sg = p.get('C_INCLUDE_SG', '?')
            item('DMA simple mode (C_INCLUDE_SG=0)', str(sg) == '0', 'C_INCLUDE_SG=%s' % sg)
            print('      MM2S tdata=%s S2MM tdata=%s SG_LENGTH_WIDTH=%s' % (
                p.get('C_M_AXIS_MM2S_TDATA_WIDTH', '?'), p.get('C_S_AXIS_S2MM_TDATA_WIDTH', '?'),
                p.get('C_SG_LENGTH_WIDTH', '?')))
    except Exception as e:
        item('hwh 解析', False, repr(e))

devs = sorted(d for d in os.listdir('/dev') if d.startswith('video')) if os.path.isdir('/dev') else []
item('USB 攝影機 /dev/video*', bool(devs), ', '.join(devs))
if devs:
    try:
        import cv2
        cap = cv2.VideoCapture(0)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
        good, f = cap.read()
        cap.release()
        item('攝影機讀取', bool(good), 'frame %s' % (f.shape,) if good else '讀取失敗（是否被其他 notebook 佔用？）')
    except Exception as e:
        item('攝影機讀取', False, repr(e))

print('\n結果：%s' % ('全部通過，可以執行 verify_fpga.py' if ok else '有項目未通過，請先處理（見 README 疑難排解）'))

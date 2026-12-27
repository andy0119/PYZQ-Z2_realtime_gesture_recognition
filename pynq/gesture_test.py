# -*- coding: utf-8 -*-
"""
gesture_test.py -- 真人手勢 0~5 正確率測試（隨機出題，每題獨立判定一次）

流程：畫面提示數字 → 準備時間 → 判定時間（重新投票）→ 記錄判定結束時的穩定結果
結果寫入 gesture_test/<時間>_<條件>/trials.csv，每題另存一張影像供事後核對。

用法（在 notebook 執行完第 3 格、已有 pipe 與 cam 之後）：
    from gesture_test import run_test
    handle = display(None, display_id=True)
    run_test(pipe, cam, lambda im: handle.update(Image(data=cv2.imencode('.jpg', im)[1].tobytes())))
"""
import csv
import os
import random
import time
import numpy as np
import cv2

from gesture import Voter, draw_result


def _screen(vis, big, small, color, ratio=0.0):
    """影像上方加提示列；cv2.putText 只支援英文"""
    bar = np.full((90, vis.shape[1], 3), 30, np.uint8)
    cv2.putText(bar, big, (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.8, color, 4)
    cv2.putText(bar, small, (330, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
    cv2.rectangle(bar, (0, 82), (int(vis.shape[1] * min(1.0, ratio)), 90), color, -1)
    return np.vstack([bar, vis])


def run_test(pipe, cam, show, per_gesture=10, prep_s=2.2, judge_s=1.0,
             label='normal', seed=None, wait_s=300, out_root='gesture_test'):
    """show(img)：顯示一張 BGR 影像。回傳 trials（list of dict）"""
    # 1. 等待使用者準備好：張開手掌（5）維持 1.5 秒
    pipe.voter = Voter(5, 4)
    t0, hold, n = time.monotonic(), None, 0
    while True:
        frame = cam.read_or_raise()
        r = pipe.step(frame)
        now = time.monotonic()
        if r['fingers'] == 5 and r['stable'] == 5:
            hold = hold or now
        else:
            hold = None
        n += 1
        if n % 3 == 0:
            vis = draw_result(frame, r['mask'], r['fingers'], r['stable'], r['info'], None, pipe.mode)
            show(_screen(vis, 'READY?', 'open hand (5) to start', (0, 255, 255),
                         (now - hold) / 1.5 if hold else 0))
        if hold and now - hold >= 1.5:
            break
        if now - t0 > wait_s:
            print('等待逾時，尚未開始測試')
            return []

    # 2. 隨機出題
    order = [g for g in range(6) for _ in range(per_gesture)]
    random.Random(seed).shuffle(order)
    out = os.path.join(out_root, time.strftime('%m%d_%H%M%S') + '_' + label)
    os.makedirs(out)
    trials = []
    with open(os.path.join(out, 'trials.csv'), 'w', newline='') as f:
        wr = csv.writer(f)
        wr.writerow(['trial', 'target', 'result', 'correct', 'frames', 'raw_correct', 'led'])
        for i, target in enumerate(order):
            t_prompt, judging, raws, n = time.monotonic(), False, [], 0
            while True:
                frame = cam.read_or_raise()
                now = time.monotonic() - t_prompt
                if not judging and now >= prep_s:
                    judging = True
                    pipe.voter = Voter(5, 4)        # 重新投票，不沿用前一題結果
                r = pipe.step(frame)
                if judging:
                    raws.append(r['fingers'])
                n += 1
                if n % 3 == 0:
                    vis = draw_result(frame, r['mask'], r['fingers'], r['stable'], r['info'], None, pipe.mode)
                    show(_screen(vis, 'SHOW %d' % target,
                                 '%d/%d  %s' % (i + 1, len(order), 'HOLD!' if judging else 'get ready'),
                                 (0, 0, 255) if judging else (0, 255, 0),
                                 (now - prep_s) / judge_s if judging else now / prep_s))
                if now >= prep_s + judge_s:
                    break
            res = r['stable']
            t = {'trial': i + 1, 'target': target, 'result': res, 'correct': res == target,
                 'frames': len(raws), 'raw_correct': sum(x == target for x in raws),
                 'led': format(r['led'], '04b')}
            trials.append(t)
            wr.writerow([t['trial'], target, '' if res is None else res, int(t['correct']),
                         t['frames'], t['raw_correct'], t['led']])
            f.flush()
            vis = draw_result(frame, r['mask'], r['fingers'], res, r['info'], None, 'target=%d' % target)
            cv2.imwrite(os.path.join(out, '%03d_t%d_r%s.jpg' % (i + 1, target, 'N' if res is None else res)), vis)
    print('資料夾：', out)
    summary(trials)
    return trials


def summary(trials):
    print('手勢  次數  正確  錯誤  無法辨識  正確率')
    for g in list(range(6)) + [None]:
        s = [t for t in trials if g is None or t['target'] == g]
        if not s:
            continue
        ok = sum(t['correct'] for t in s)
        unk = sum(t['result'] is None for t in s)
        print('%-4s  %4d  %4d  %4d  %8d  %5.1f%%' % ('全部' if g is None else g, len(s), ok,
                                                  len(s) - ok - unk, unk, 100.0 * ok / len(s)))

# PYNQ-Z2 即時手勢辨識（FPGA 硬體加速）

用 USB 攝影機拍手，由 FPGA 做影像前處理，ARM 計算比了幾根手指（0～5），再用板子上的 LD0～LD3 顯示結果。

```
USB 攝影機 → ARM → DMA → FPGA 前處理（skin_seg）→ DMA → ARM 數手指 → LED
```

- **FPGA（PL）**：BGR 轉 YCrCb、膚色二值化、3×3 侵蝕與膨脹，輸出黑白遮罩
- **ARM（PS）**：找輪廓、數指縫、5 幀投票、控制 LED

## 環境

| 項目 | 版本 |
|---|---|
| 開發板 | PYNQ-Z2 |
| 板子系統 | PYNQ 2.6、Python 3.6、OpenCV 3.4.3 |
| 攝影機 | USB 攝影機 |
| 建置工具（重新建置硬體才需要） | Vitis HLS / Vivado 2020.2 |

## 怎麼用

`pynq/overlay/` 已附上建置好的 `gesture.bit` 和 `gesture.hwh`，可以直接執行，不需要重燒 SD 卡。

1. 電腦網卡設為 `192.168.2.1`，板子接上網路線和 USB 攝影機後開機。
2. 用檔案總管開啟 `\\192.168.2.99\xilinx\jupyter_notebooks`，建立 `gesture_fpga` 資料夾。
3. 把 `pynq/` 裡的所有檔案（包含 `overlay` 資料夾）複製進去。
4. 用瀏覽器開啟 `http://192.168.2.99:9090`，打開 `gesture_fpga/gesture_fpga.ipynb`，由上往下執行 4 格：

| 格子 | 功能 | 正常結果 |
|---|---|---|
| 第 1 格 | 環境檢查 | 全部通過 |
| 第 2 格 | FPGA 硬體驗證 | ALL PASSED |
| 第 3 格 | 載入 FPGA、開啟攝影機 | overlay loaded |
| 第 4 格 | 即時辨識 60 秒 | 畫面顯示手指數，LED 跟著變化 |

比手勢時手掌正對鏡頭、手指朝上，臉不要入鏡。要再辨識一次，從第 3 格重新執行。

### LED 顯示

| 手指數 | LED |
|---|---|
| 0（握拳） | 全滅 |
| 1～4 | 亮對應的顆數 |
| 5（張開） | 四顆一起閃爍 |
| 沒有手 | 維持原本狀態 |

### 用終端機執行

也可以在 Jupyter 的 Terminal 進到 `gesture_fpga` 資料夾執行。攝影機一次只能給一個程式用，請先關閉正在執行的 notebook（Shutdown）。

```bash
python3 check_env.py              # 環境檢查
python3 verify_fpga.py            # FPGA 硬體驗證
python3 main.py --mode fpga       # 即時辨識（ARM + FPGA），Ctrl+C 結束
python3 main.py --mode arm        # 即時辨識（只用 ARM）
python3 benchmark.py --live       # 比較兩種模式的效能
```

## 每個程式在做什麼

### `hls/`：FPGA 電路設計

| 檔案 | 說明 |
|---|---|
| `skin_seg.cpp` | 影像前處理電路，分成色彩轉換與膚色判斷、侵蝕、膨脹、打包輸出四級 |
| `skin_seg.h` | 電路的介面、資料格式和影像大小上限 |
| `skin_seg_tb.cpp` | 測試平台，合成電路前先檢查計算結果 |
| `run_hls.tcl` | Vitis HLS 腳本：C 模擬、合成、匯出 IP |

### `vivado/`：系統整合

| 檔案 | 說明 |
|---|---|
| `build_overlay.tcl` | 把 ARM、DMA、skin_seg、GPIO 接起來，產生 bitstream |
| `pynq_z2_leds.xdc` | LD0～LD3 的腳位設定 |

### `pynq/`：在板子上執行

| 檔案 | 說明 |
|---|---|
| `gesture_fpga.ipynb` | 主要操作介面，依序執行檢查、驗證和即時辨識 |
| `main.py` | 終端機版的即時辨識主程式 |
| `pipeline.py` | 讀取攝影機，並串接前處理、手勢辨識、投票和 LED |
| `fpga_pre.py` | 載入 bitstream，用 DMA 和 FPGA 交換影像，控制 LED；也包含 ARM 版前處理 |
| `gesture.py` | 從遮罩計算手指數、5 幀投票、決定 LED 亮法、畫出辨識結果 |
| `check_env.py` | 檢查套件版本、檔案和攝影機 |
| `verify_fpga.py` | 把 FPGA 輸出和標準答案逐像素比對 |
| `benchmark.py` | 比較只用 ARM 和 ARM + FPGA 的速度 |
| `gesture_test.py` | 真人手勢正確率測試，隨機出題並記錄結果（用法寫在檔案開頭） |
| `perf.py` | 計算 CPU 使用率和各階段時間 |
| `testimg.py` | 產生合成手勢影像，沒有攝影機也能測試 |
| `overlay/gesture.bit` | 載入 FPGA 的電路檔 |
| `overlay/gesture.hwh` | 記錄電路裡的 IP 和位址，給 PYNQ 讀取 |

## 重新建置硬體

只有修改 `hls/` 或 `vivado/` 才需要。電腦要先安裝 PYNQ-Z2 board files 和 Xilinx Y2K22 修補，然後在已載入 Xilinx 2020.2 環境的命令提示字元，進到專案資料夾執行：

```bat
vitis_hls -f hls/run_hls.tcl
vivado -mode batch -source vivado/build_overlay.tcl
```

完成後 `gesture.bit` 和 `gesture.hwh` 會直接輸出到 `pynq/overlay/`。

## 實測結果

| 640×480 | 前處理時間 | 即時 FPS |
|---|---|---|
| 只用 ARM | 26.02 ms | 13.6 |
| ARM + FPGA | 13.09 ms | 16.7 |

- 前處理加速 1.99 倍
- FPGA 輸出和標準答案比對 21 組影像，0 個像素錯誤
- 真人手勢 60 題答對 53 題，正確率 88.3%

## 作者

謝宗沛、張庭豐

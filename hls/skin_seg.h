// ============================================================================
// skin_seg.h  --  PYNQ-Z2 手勢辨識：PL 端影像前處理 IP（Vitis HLS 2020.2）
//
// 功能：BGR -> YCrCb -> 膚色閾值二值化 -> 3x3 形態學開運算（erode + dilate）
//
// 資料格式（AXI4-Stream，皆為 32-bit）：
//   in_stream : 原始 BGR888 影像位元組依記憶體順序打包，每 3 個 word = 4 個像素
//               little-endian：word0 的 byte0=B0 byte1=G0 byte2=R0 byte3=B1，word1 byte0=G1 ...
//               word 數 = rows*cols*3/4（DMA MM2S 直接送 numpy 的 HxWx3 uint8 緩衝區）
//   out_stream: 二值遮罩，每個 word 含 4 個像素（每像素 1 byte，0 或 255）
//               word 數 = rows*cols/4，最後一個 word 帶 TLAST=1
//
// 限制：cols <= MAX_W、rows <= MAX_H，且 rows*cols 必須是 4 的倍數。
// ============================================================================
#ifndef SKIN_SEG_H
#define SKIN_SEG_H

#include <ap_int.h>
#include <ap_axi_sdata.h>
#include <hls_stream.h>

#define MAX_W 640
#define MAX_H 480

// 32-bit AXI4-Stream，含 TKEEP/TSTRB/TLAST（TUSER/TID/TDEST 各 1 bit，DMA 端不連接）
typedef ap_axiu<32, 1, 1, 1> axis_t;
typedef ap_uint<1> bit_t;

void skin_seg(hls::stream<axis_t> &in_stream,
              hls::stream<axis_t> &out_stream,
              int rows, int cols,
              int y_min, int y_max,
              int cr_min, int cr_max,
              int cb_min, int cb_max,
              int morph_en);

#endif

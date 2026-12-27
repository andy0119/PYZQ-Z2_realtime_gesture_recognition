// ============================================================================
// skin_seg.cpp  --  PL 端影像前處理（Vitis HLS 2020.2，Zynq-7020 @100MHz）
//
// DATAFLOW 管線：
//   bgr_to_mask  : 讀 3 個 32-bit word -> 4 個 BGR 像素 -> YCrCb -> 膚色閾值 -> 1-bit
//   morph3x3<0>  : 3x3 erode  （line buffer，II=1）
//   morph3x3<1>  : 3x3 dilate （line buffer，II=1）  => erode+dilate = opening
//   pack_out     : 4 個 1-bit 像素 -> 1 個 32-bit word（0x00/0xFF），最後一個 word TLAST=1
//
// YCrCb 轉換使用與 OpenCV cv::cvtColor(COLOR_BGR2YCrCb) 相同的 14-bit 定點係數。
// verify_fpga.py 以相同的整數公式（golden_preprocess）逐像素驗證 PL 輸出；
// ARM 版 OpenCV 預設以 Carotene 加速 cvtColor，Cr/Cb 直接由 RGB 計算，捨入最多差 1，
// 因此與板上 OpenCV 的遮罩比對會有少量像素差異。
// 形態學邊界處理同 OpenCV 預設（影像外的像素不參與運算）。
// ============================================================================
#include "skin_seg.h"

// OpenCV RGB2YCrCb_i 係數（yuv_shift = 14）
#define C_R2Y  4899
#define C_G2Y  9617
#define C_B2Y  1868
#define C_CR   11682
#define C_CB   9241
#define YUV_SHIFT 14
#define YUV_HALF  (1 << (YUV_SHIFT - 1))
#define YUV_DELTA (128 << YUV_SHIFT)

static int sat_u8(int v) {
#pragma HLS INLINE
    return v < 0 ? 0 : (v > 255 ? 255 : v);
}

// ---------------------------------------------------------------------------
// Stage 1：色彩空間轉換 + 膚色閾值
// ---------------------------------------------------------------------------
static void bgr_to_mask(hls::stream<axis_t> &in, hls::stream<bit_t> &out,
                        int rows, int cols,
                        int y_min, int y_max, int cr_min, int cr_max,
                        int cb_min, int cb_max) {
    const int ngroups = (rows * cols) >> 2;
GROUP_LOOP:
    for (int g = 0; g < ngroups; g++) {
#pragma HLS LOOP_TRIPCOUNT min=4800 max=76800
#pragma HLS PIPELINE II=4
        axis_t w0 = in.read();
        axis_t w1 = in.read();
        axis_t w2 = in.read();
        ap_uint<96> bytes;
        bytes.range(31, 0)  = w0.data;
        bytes.range(63, 32) = w1.data;
        bytes.range(95, 64) = w2.data;
    PIX_LOOP:
        for (int k = 0; k < 4; k++) {
#pragma HLS UNROLL
            int b = bytes.range(24 * k + 7,  24 * k);
            int gg = bytes.range(24 * k + 15, 24 * k + 8);
            int r = bytes.range(24 * k + 23, 24 * k + 16);

            int y  = (b * C_B2Y + gg * C_G2Y + r * C_R2Y + YUV_HALF) >> YUV_SHIFT;
            int cr = sat_u8(((r - y) * C_CR + YUV_DELTA + YUV_HALF) >> YUV_SHIFT);
            int cb = sat_u8(((b - y) * C_CB + YUV_DELTA + YUV_HALF) >> YUV_SHIFT);

            bit_t skin = (y  >= y_min  && y  <= y_max &&
                          cr >= cr_min && cr <= cr_max &&
                          cb >= cb_min && cb <= cb_max) ? 1 : 0;
            out.write(skin);
        }
    }
}

// ---------------------------------------------------------------------------
// Stage 2/3：3x3 形態學運算（OP=0 erode，OP=1 dilate）
// 迴圈跑 (rows+1)*(cols+1) 次，輸出延遲一列一行，總輸出 rows*cols 個像素。
// en=0 時直接輸出中心像素（bypass）。
// ---------------------------------------------------------------------------
template <int OP>
static void morph3x3(hls::stream<bit_t> &in, hls::stream<bit_t> &out,
                     int rows, int cols, int en) {
    bit_t lb0[MAX_W];   // 第 r-2 列
    bit_t lb1[MAX_W];   // 第 r-1 列
#pragma HLS DEPENDENCE variable=lb0 inter false
#pragma HLS DEPENDENCE variable=lb1 inter false
    bit_t w[3][3];
#pragma HLS ARRAY_PARTITION variable=w complete dim=0

    int r = 0, c = 0;
    const int total = (rows + 1) * (cols + 1);
MORPH_LOOP:
    for (int i = 0; i < total; i++) {
#pragma HLS LOOP_TRIPCOUNT min=19481 max=308481
#pragma HLS PIPELINE II=1
        bit_t top = 0, mid = 0, bot = 0;
        if (c < cols) {
            top = lb0[c];
            mid = lb1[c];
            if (r < rows) bot = in.read();
            lb0[c] = mid;
            lb1[c] = bot;
        }
        // 視窗左移，新的一行放在最右邊
        for (int k = 0; k < 3; k++) {
#pragma HLS UNROLL
            w[k][0] = w[k][1];
            w[k][1] = w[k][2];
        }
        w[0][2] = top;
        w[1][2] = mid;
        w[2][2] = bot;

        if (r >= 1 && c >= 1) {
            const int orow = r - 1, ocol = c - 1;
            bit_t res = (OP == 0) ? 1 : 0;
            for (int di = 0; di < 3; di++) {
#pragma HLS UNROLL
                for (int dj = 0; dj < 3; dj++) {
#pragma HLS UNROLL
                    const int rr = orow - 1 + di;
                    const int cc = ocol - 1 + dj;
                    const bool valid = (rr >= 0) && (rr < rows) && (cc >= 0) && (cc < cols);
                    if (valid) {
                        if (OP == 0) res = res & w[di][dj];
                        else         res = res | w[di][dj];
                    }
                }
            }
            if (!en) res = w[1][1];
            out.write(res);
        }

        if (c == cols) { c = 0; r++; }
        else           { c++; }
    }
}

// ---------------------------------------------------------------------------
// Stage 4：打包輸出，設定 TKEEP/TSTRB/TLAST
// ---------------------------------------------------------------------------
static void pack_out(hls::stream<bit_t> &in, hls::stream<axis_t> &out,
                     int rows, int cols) {
    const int ngroups = (rows * cols) >> 2;
PACK_LOOP:
    for (int g = 0; g < ngroups; g++) {
#pragma HLS LOOP_TRIPCOUNT min=4800 max=76800
#pragma HLS PIPELINE II=4
        ap_uint<32> d = 0;
        for (int k = 0; k < 4; k++) {
#pragma HLS UNROLL
            bit_t p = in.read();
            d.range(8 * k + 7, 8 * k) = p ? 0xFF : 0x00;
        }
        axis_t o;
        o.data = d;
        o.keep = 0xF;
        o.strb = 0xF;
        o.user = 0;
        o.id   = 0;
        o.dest = 0;
        o.last = (g == ngroups - 1) ? 1 : 0;
        out.write(o);
    }
}

// ---------------------------------------------------------------------------
// Top
// ---------------------------------------------------------------------------
void skin_seg(hls::stream<axis_t> &in_stream,
              hls::stream<axis_t> &out_stream,
              int rows, int cols,
              int y_min, int y_max,
              int cr_min, int cr_max,
              int cb_min, int cb_max,
              int morph_en) {
#pragma HLS INTERFACE axis port=in_stream
#pragma HLS INTERFACE axis port=out_stream
#pragma HLS INTERFACE s_axilite port=rows     bundle=control
#pragma HLS INTERFACE s_axilite port=cols     bundle=control
#pragma HLS INTERFACE s_axilite port=y_min    bundle=control
#pragma HLS INTERFACE s_axilite port=y_max    bundle=control
#pragma HLS INTERFACE s_axilite port=cr_min   bundle=control
#pragma HLS INTERFACE s_axilite port=cr_max   bundle=control
#pragma HLS INTERFACE s_axilite port=cb_min   bundle=control
#pragma HLS INTERFACE s_axilite port=cb_max   bundle=control
#pragma HLS INTERFACE s_axilite port=morph_en bundle=control
#pragma HLS INTERFACE s_axilite port=return   bundle=control
#pragma HLS DATAFLOW

    hls::stream<bit_t> s_mask("s_mask");
    hls::stream<bit_t> s_erode("s_erode");
    hls::stream<bit_t> s_open("s_open");
#pragma HLS STREAM variable=s_mask  depth=8
#pragma HLS STREAM variable=s_erode depth=8
#pragma HLS STREAM variable=s_open  depth=8

    bgr_to_mask(in_stream, s_mask, rows, cols,
                y_min, y_max, cr_min, cr_max, cb_min, cb_max);
    morph3x3<0>(s_mask, s_erode, rows, cols, morph_en);
    morph3x3<1>(s_erode, s_open, rows, cols, morph_en);
    pack_out(s_open, out_stream, rows, cols);
}

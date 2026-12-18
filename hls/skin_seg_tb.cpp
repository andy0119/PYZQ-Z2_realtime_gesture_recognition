// ============================================================================
// skin_seg_tb.cpp  --  C++ Testbench（csim / cosim 共用）
//
// 1. 產生合成測試影像（背景雜訊 + 膚色手掌 + 5 根手指 + 椒鹽雜點）
//    若 argv[1] 給了 P6 格式的 .ppm 檔，則改用該影像（csim_design -argv "xxx.ppm"）
// 2. 以純軟體 golden model（與 OpenCV 相同公式）計算預期遮罩
// 3. 執行 HLS DUT，檢查：輸出 word 數、TLAST 位置、TKEEP、每個像素值
// 4. 輸出 tb_input.ppm / tb_golden.pgm / tb_hls.pgm 方便目視檢查
// 測試多種尺寸與 morph_en=0/1，全部通過回傳 0。
// ============================================================================
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include <string>
#include "skin_seg.h"

struct Params {
    int y_min, y_max, cr_min, cr_max, cb_min, cb_max;
};

static const Params DEF = {0, 255, 133, 173, 77, 127};

// ------------------------------- golden model -------------------------------
static int sat(int v) { return v < 0 ? 0 : (v > 255 ? 255 : v); }

static void golden(const std::vector<unsigned char> &bgr, int rows, int cols,
                   const Params &p, int morph_en, std::vector<unsigned char> &out) {
    const int n = rows * cols;
    std::vector<unsigned char> m(n), e(n);
    for (int i = 0; i < n; i++) {
        int b = bgr[3 * i], g = bgr[3 * i + 1], r = bgr[3 * i + 2];
        int y  = (b * 1868 + g * 9617 + r * 4899 + 8192) >> 14;
        int cr = sat(((r - y) * 11682 + (128 << 14) + 8192) >> 14);
        int cb = sat(((b - y) * 9241  + (128 << 14) + 8192) >> 14);
        m[i] = (y >= p.y_min && y <= p.y_max && cr >= p.cr_min && cr <= p.cr_max &&
                cb >= p.cb_min && cb <= p.cb_max) ? 1 : 0;
    }
    out.assign(n, 0);
    if (!morph_en) {
        for (int i = 0; i < n; i++) out[i] = m[i] ? 255 : 0;
        return;
    }
    for (int pass = 0; pass < 2; pass++) {        // 0: erode m->e, 1: dilate e->out
        const std::vector<unsigned char> &src = pass == 0 ? m : e;
        for (int r = 0; r < rows; r++)
            for (int c = 0; c < cols; c++) {
                int v = pass == 0 ? 1 : 0;
                for (int dr = -1; dr <= 1; dr++)
                    for (int dc = -1; dc <= 1; dc++) {
                        int rr = r + dr, cc = c + dc;
                        if (rr < 0 || rr >= rows || cc < 0 || cc >= cols) continue;
                        if (pass == 0) v &= src[rr * cols + cc];
                        else           v |= src[rr * cols + cc];
                    }
                if (pass == 0) e[r * cols + c] = v;
                else           out[r * cols + c] = v ? 255 : 0;
            }
    }
}

// ------------------------------- test image ---------------------------------
static void make_image(std::vector<unsigned char> &bgr, int rows, int cols, unsigned seed) {
    srand(seed);
    bgr.resize(rows * cols * 3);
    for (int i = 0; i < rows * cols * 3; i++) bgr[i] = rand() & 0xFF;   // 隨機背景
    const unsigned char SB = 120, SG = 150, SR = 210;                    // 膚色 (B,G,R)
    int cx = cols / 2, cy = rows * 2 / 3, pr = rows / 5;
    for (int r = 0; r < rows; r++)
        for (int c = 0; c < cols; c++) {
            bool skin = (r - cy) * (r - cy) + (c - cx) * (c - cx) <= pr * pr;   // 手掌
            for (int f = 0; f < 5; f++) {                                       // 手指
                int fx = cx - pr + f * pr / 2;
                if (c >= fx - pr / 8 && c <= fx + pr / 8 && r >= cy - 2 * pr && r <= cy) skin = true;
            }
            if (skin) {
                int i = 3 * (r * cols + c);
                bgr[i] = SB; bgr[i + 1] = SG; bgr[i + 2] = SR;
            }
        }
    for (int k = 0; k < rows * cols / 200; k++) {        // 孤立雜點（opening 應移除）
        int i = 3 * (rand() % (rows * cols));
        bgr[i] = SB; bgr[i + 1] = SG; bgr[i + 2] = SR;
    }
}

static bool load_ppm(const char *path, std::vector<unsigned char> &bgr, int &rows, int &cols) {
    FILE *f = fopen(path, "rb");
    if (!f) return false;
    char magic[3] = {0};
    int maxv;
    if (fscanf(f, "%2s %d %d %d", magic, &cols, &rows, &maxv) != 4 || strcmp(magic, "P6") || maxv != 255) {
        fclose(f); return false;
    }
    fgetc(f);
    std::vector<unsigned char> rgb(rows * cols * 3);
    size_t got = fread(rgb.data(), 1, rgb.size(), f);
    fclose(f);
    if (got != rgb.size()) return false;
    bgr.resize(rgb.size());
    for (int i = 0; i < rows * cols; i++) {
        bgr[3 * i] = rgb[3 * i + 2]; bgr[3 * i + 1] = rgb[3 * i + 1]; bgr[3 * i + 2] = rgb[3 * i];
    }
    return true;
}

static void save_pgm(const char *path, const std::vector<unsigned char> &m, int rows, int cols) {
    FILE *f = fopen(path, "wb");
    if (!f) return;
    fprintf(f, "P5\n%d %d\n255\n", cols, rows);
    fwrite(m.data(), 1, m.size(), f);
    fclose(f);
}

static void save_ppm(const char *path, const std::vector<unsigned char> &bgr, int rows, int cols) {
    FILE *f = fopen(path, "wb");
    if (!f) return;
    fprintf(f, "P6\n%d %d\n255\n", cols, rows);
    for (int i = 0; i < rows * cols; i++) {
        unsigned char px[3] = {bgr[3 * i + 2], bgr[3 * i + 1], bgr[3 * i]};
        fwrite(px, 1, 3, f);
    }
    fclose(f);
}

// ------------------------------- run one case -------------------------------
static int run_case(const std::vector<unsigned char> &bgr, int rows, int cols,
                    const Params &p, int morph_en, bool dump) {
    const int n = rows * cols;
    const int nin = n * 3 / 4, nout = n / 4;

    hls::stream<axis_t> sin("tb_in"), sout("tb_out");
    for (int i = 0; i < nin; i++) {
        axis_t w;
        unsigned v = bgr[4 * i] | (bgr[4 * i + 1] << 8) | (bgr[4 * i + 2] << 16) |
                     ((unsigned)bgr[4 * i + 3] << 24);
        w.data = v; w.keep = 0xF; w.strb = 0xF; w.user = 0; w.id = 0; w.dest = 0;
        w.last = (i == nin - 1);
        sin.write(w);
    }

    skin_seg(sin, sout, rows, cols, p.y_min, p.y_max, p.cr_min, p.cr_max,
             p.cb_min, p.cb_max, morph_en);

    std::vector<unsigned char> hw(n, 0), ref;
    golden(bgr, rows, cols, p, morph_en, ref);

    int errors = 0, words = 0;
    while (!sout.empty()) {
        axis_t o = sout.read();
        if (words < nout) {
            unsigned d = o.data.to_uint();
            for (int k = 0; k < 4; k++) hw[4 * words + k] = (d >> (8 * k)) & 0xFF;
        }
        bool want_last = (words == nout - 1);
        if ((bool)o.last != want_last) {
            if (errors < 10) printf("  TLAST error at word %d (last=%d)\n", words, (int)o.last);
            errors++;
        }
        if (o.keep.to_uint() != 0xF) {
            if (errors < 10) printf("  TKEEP error at word %d\n", words);
            errors++;
        }
        words++;
    }
    if (words != nout) {
        printf("  word count error: got %d, expect %d\n", words, nout);
        errors++;
    }
    if (!sin.empty()) {
        printf("  input stream not fully consumed (%d words left)\n", (int)sin.size());
        errors++;
    }
    int pix_err = 0, skin = 0;
    for (int i = 0; i < n; i++) {
        if (hw[i] != ref[i]) {
            if (pix_err < 5) printf("  pixel mismatch @(%d,%d): hw=%d ref=%d\n",
                                    i / cols, i % cols, hw[i], ref[i]);
            pix_err++;
        }
        skin += ref[i] ? 1 : 0;
    }
    errors += pix_err;
    printf("[%s] %dx%d morph_en=%d  skin_pixels=%d  pixel_errors=%d  total_errors=%d\n",
           errors ? "FAIL" : "PASS", cols, rows, morph_en, skin, pix_err, errors);
    if (dump) {
        save_ppm("tb_input.ppm", bgr, rows, cols);
        save_pgm("tb_golden.pgm", ref, rows, cols);
        save_pgm("tb_hls.pgm", hw, rows, cols);
    }
    return errors;
}

int main(int argc, char **argv) {
    int fails = 0;
    std::vector<unsigned char> img;
    int rows = 240, cols = 320;

    if (argc > 1 && load_ppm(argv[1], img, rows, cols)) {
        printf("Using input image %s (%dx%d)\n", argv[1], cols, rows);
        if ((rows * cols) % 4 || cols > MAX_W || rows > MAX_H) {
            printf("Image size not supported\n");
            return 1;
        }
    } else {
        make_image(img, rows, cols, 1);
    }
    fails += run_case(img, rows, cols, DEF, 1, true) ? 1 : 0;   // 主要測試 320x240 + opening
    fails += run_case(img, rows, cols, DEF, 0, false) ? 1 : 0;  // bypass 形態學

#ifndef COSIM_FAST
    // 其他尺寸：驗證可變尺寸與 line buffer 邊界（cosim 時可定義 COSIM_FAST 略過以加速）
    std::vector<unsigned char> img2;
    make_image(img2, 48, 64, 2);
    fails += run_case(img2, 48, 64, DEF, 1, false) ? 1 : 0;
    make_image(img2, 480, 640, 3);
    fails += run_case(img2, 480, 640, DEF, 1, false) ? 1 : 0;
    Params tight = {40, 230, 140, 165, 85, 120};
    make_image(img2, 240, 320, 4);
    fails += run_case(img2, 240, 320, tight, 1, false) ? 1 : 0;
#endif

    if (fails) printf("\n*** TEST FAILED (%d case(s)) ***\n", fails);
    else       printf("\n*** ALL TESTS PASSED ***\n");
    return fails ? 1 : 0;
}

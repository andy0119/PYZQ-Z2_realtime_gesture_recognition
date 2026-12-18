# ============================================================================
# run_hls.tcl  --  Vitis HLS 2020.2 建置腳本
#
# 用法（在 Windows「Vitis HLS 2020.2 Command Prompt」或已 call settings64.bat 的 cmd）：
#     cd <專案根目錄>
#     vitis_hls -f hls/run_hls.tcl
#
# 產出：build/hls/skin_seg_prj/solution1/impl/ip/   （Vivado IP repository）
#       build/hls/skin_seg_prj/solution1/syn/report/skin_seg_csynth.rpt
#
# 環境變數（可選）：
#     HLS_COSIM=1   執行 C/RTL co-simulation（約數分鐘）
# ============================================================================

set script_dir [file dirname [file normalize [info script]]]
set root_dir   [file normalize "$script_dir/.."]
set build_dir  "$root_dir/build/hls"
file mkdir $build_dir
cd $build_dir

set run_cosim 0
if {[info exists ::env(HLS_COSIM)] && $::env(HLS_COSIM) eq "1"} { set run_cosim 1 }

open_project -reset skin_seg_prj
set_top skin_seg
add_files     "$script_dir/skin_seg.cpp" -cflags "-I$script_dir"
add_files -tb "$script_dir/skin_seg_tb.cpp" -cflags "-I$script_dir"

open_solution -reset "solution1" -flow_target vivado
set_part {xc7z020clg400-1}
create_clock -period 10 -name default
# 控制協定使用預設 ap_ctrl_hs：PYNQ 每張影像寫一次 ap_start

puts "==== \[1/4\] C Simulation ===="
csim_design

puts "==== \[2/4\] C Synthesis ===="
csynth_design

if {$run_cosim} {
    puts "==== \[3/4\] C/RTL Co-simulation ===="
    cosim_design -tool xsim -rtl verilog -trace_level none
} else {
    puts "==== \[3/4\] Co-simulation skipped (set HLS_COSIM=1 to enable) ===="
}

puts "==== \[4/4\] Export IP ===="
# 注意：Vivado/Vitis HLS 2020.2 在 2022/1/1 之後 export 會失敗
# （錯誤訊息 "bad lexical cast"），需先套用 Xilinx AR# 76960 的 y2k22_patch。
if {[catch {export_design -format ip_catalog -vendor "user.org" -library "hls" \
                -version "1.0" -display_name "skin_seg" \
                -description "BGR->YCrCb skin segmentation + 3x3 opening"} err]} {
    puts "ERROR: export_design failed: $err"
    puts "HINT : 若訊息含 'bad lexical cast'，請套用 Xilinx AR# 76960 y2k22_patch 後重跑。"
    exit 1
}

puts ""
puts "HLS done."
puts "  IP repo : $build_dir/skin_seg_prj/solution1/impl/ip"
puts "  Report  : $build_dir/skin_seg_prj/solution1/syn/report/skin_seg_csynth.rpt"
exit 0

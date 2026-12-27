# ============================================================================
# build_overlay.tcl  --  Vivado 2020.2 Block Design + Bitstream 建置腳本
#
# 用法（先完成 hls/run_hls.tcl）：
#     cd <專案根目錄>
#     vivado -mode batch -source vivado/build_overlay.tcl
#
# 硬體架構：
#   PS7 M_AXI_GP0 ─┬─> AXI DMA  S_AXI_LITE   (0x4040_0000 附近，自動分配)
#                  ├─> skin_seg s_axi_control
#                  └─> AXI GPIO S_AXI  ──> leds[3:0] (LD0~LD3)
#   AXI DMA M_AXI_MM2S / M_AXI_S2MM ──> PS7 S_AXI_HP0 ──> DDR
#   AXI DMA M_AXIS_MM2S ──> skin_seg in_stream
#   skin_seg out_stream ──> AXI DMA S_AXIS_S2MM
#   FCLK_CLK0 = 100 MHz，全部 PL 同一時脈；reset 由 proc_sys_reset 產生
#
# 產出（直接輸出到 pynq/overlay/）：
#   gesture.bit、gesture.hwh、reports/*.rpt
# ============================================================================

set script_dir [file dirname [file normalize [info script]]]
set root_dir   [file normalize "$script_dir/.."]
set proj_name  gesture_fpga
set proj_dir   "$root_dir/build/vivado"
set bd_name    gesture
set part       xc7z020clg400-1
set ip_repo    "$root_dir/build/hls/skin_seg_prj/solution1/impl/ip"
set out_dir    "$root_dir/pynq/overlay"   ;# fpga_pre.py 優先載入這裡的 bitstream
set jobs       4

# ---------------------------------------------------------------- 檢查環境
set vver [version -short]
puts "Vivado version: $vver"
if {$vver ne "2020.2"} {
    puts "WARNING: 此腳本針對 Vivado 2020.2 撰寫，目前版本為 $vver，IP 版本或路徑可能不同。"
}
if {![file exists "$ip_repo/component.xml"]} {
    error "找不到 HLS IP：$ip_repo/component.xml\n請先執行 vitis_hls -f hls/run_hls.tcl"
}

proc latest_ipdef {pattern} {
    set defs [lsort [get_ipdefs -all -filter "VLNV =~ $pattern"]]
    if {[llength $defs] == 0} { error "IP not found in catalog: $pattern" }
    return [lindex $defs end]
}

# ---------------------------------------------------------------- 建立專案
create_project $proj_name $proj_dir -part $part -force

set board_part [lindex [lsort [get_board_parts -quiet *pynq-z2*]] end]
if {$board_part eq ""} {
    error "找不到 PYNQ-Z2 board files。\n請把 TUL 提供的 pynq-z2 board file 資料夾放到\n  <Xilinx>/Vivado/2020.2/data/boards/board_files/pynq-z2/"
}
puts "Board part: $board_part"
set_property board_part $board_part [current_project]

set_property ip_repo_paths [list $ip_repo] [current_project]
update_ip_catalog -rebuild

create_bd_design $bd_name

# ---------------------------------------------------------------- Zynq PS
set ps [create_bd_cell -type ip -vlnv [latest_ipdef "xilinx.com:ip:processing_system7:*"] processing_system7_0]
apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 \
    -config {make_external "FIXED_IO, DDR" apply_board_preset "1" Master "Disable" Slave "Disable"} $ps
set_property -dict [list \
    CONFIG.PCW_USE_M_AXI_GP0 {1} \
    CONFIG.PCW_USE_S_AXI_HP0 {1} \
    CONFIG.PCW_S_AXI_HP0_DATA_WIDTH {64} \
    CONFIG.PCW_EN_CLK0_PORT {1} \
    CONFIG.PCW_EN_RST0_PORT {1} \
    CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ {100} \
] $ps

# ---------------------------------------------------------------- AXI DMA
# 簡單模式（無 Scatter-Gather）：PYNQ 2.6 的 pynq.lib.dma.DMA 驅動只支援此模式
# Stream 寬度 32-bit，與 HLS IP 的 ap_axiu<32,...> 一致
# c_sg_length_width=26：單次傳輸上限 64MB（640x480x3 = 921,600 bytes 綽綽有餘）
set dma [create_bd_cell -type ip -vlnv [latest_ipdef "xilinx.com:ip:axi_dma:*"] axi_dma_0]
set_property -dict [list \
    CONFIG.c_include_sg {0} \
    CONFIG.c_sg_length_width {26} \
    CONFIG.c_m_axi_mm2s_data_width {32} \
    CONFIG.c_m_axis_mm2s_tdata_width {32} \
    CONFIG.c_m_axi_s2mm_data_width {32} \
    CONFIG.c_s_axis_s2mm_tdata_width {32} \
    CONFIG.c_include_mm2s_dre {0} \
    CONFIG.c_include_s2mm_dre {0} \
    CONFIG.c_mm2s_burst_size {16} \
    CONFIG.c_s2mm_burst_size {16} \
] $dma

# ---------------------------------------------------------------- HLS IP
set hls [create_bd_cell -type ip -vlnv [latest_ipdef "*:hls:skin_seg:*"] skin_seg_0]

# ---------------------------------------------------------------- AXI GPIO (LED)
set gpio [create_bd_cell -type ip -vlnv [latest_ipdef "xilinx.com:ip:axi_gpio:*"] axi_gpio_0]
set_property -dict [list CONFIG.C_GPIO_WIDTH {4} CONFIG.C_ALL_OUTPUTS {1}] $gpio
create_bd_port -dir O -from 3 -to 0 leds
connect_bd_net [get_bd_pins axi_gpio_0/gpio_io_o] [get_bd_ports leds]

# ---------------------------------------------------------------- AXI-Lite 連線（GP0）
foreach slave {axi_dma_0/S_AXI_LITE skin_seg_0/s_axi_control axi_gpio_0/S_AXI} {
    apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config [list \
        Clk_master {Auto} Clk_slave {Auto} Clk_xbar {Auto} \
        Master {/processing_system7_0/M_AXI_GP0} \
        Slave  "/$slave" \
        ddr_seg {Auto} intc_ip {Auto} master_apm {0}] \
        [get_bd_intf_pins $slave]
}

# ---------------------------------------------------------------- DMA -> HP0 -> DDR
apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config [list \
    Clk_master {Auto} Clk_slave {Auto} Clk_xbar {Auto} \
    Master {/axi_dma_0/M_AXI_MM2S} \
    Slave  {/processing_system7_0/S_AXI_HP0} \
    ddr_seg {Auto} intc_ip {Auto} master_apm {0}] \
    [get_bd_intf_pins processing_system7_0/S_AXI_HP0]

apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config [list \
    Clk_master {Auto} Clk_slave {Auto} Clk_xbar {Auto} \
    Master {/axi_dma_0/M_AXI_S2MM} \
    Slave  {/processing_system7_0/S_AXI_HP0} \
    ddr_seg {Auto} intc_ip {Auto} master_apm {0}] \
    [get_bd_intf_pins axi_dma_0/M_AXI_S2MM]

# ---------------------------------------------------------------- AXI4-Stream 連線
# HLS 產生的 stream 介面名稱依參數名：in_stream / out_stream
set hls_in  [get_bd_intf_pins -quiet skin_seg_0/in_stream]
set hls_out [get_bd_intf_pins -quiet skin_seg_0/out_stream]
if {$hls_in eq "" || $hls_out eq ""} {
    puts "skin_seg_0 interface pins:"
    foreach p [get_bd_intf_pins -of_objects $hls] { puts "  $p  [get_property VLNV $p]  [get_property MODE $p]" }
    error "找不到 skin_seg_0 的 in_stream/out_stream 介面，請依上方列表修改腳本。"
}
connect_bd_intf_net [get_bd_intf_pins axi_dma_0/M_AXIS_MM2S] $hls_in
connect_bd_intf_net $hls_out [get_bd_intf_pins axi_dma_0/S_AXIS_S2MM]

# 若 skin_seg 的時脈/重置沒被自動連上（理論上 axi4 automation 已處理），補連
foreach {pin net_src} {ap_clk processing_system7_0/FCLK_CLK0} {
    set p [get_bd_pins skin_seg_0/$pin]
    if {[llength [get_bd_nets -quiet -of_objects $p]] == 0} {
        connect_bd_net [get_bd_pins $net_src] $p
    }
}
set rstp [get_bd_pins skin_seg_0/ap_rst_n]
if {[llength [get_bd_nets -quiet -of_objects $rstp]] == 0} {
    set rst_cell [lindex [get_bd_cells -filter {VLNV =~ "*proc_sys_reset*"}] 0]
    connect_bd_net [get_bd_pins $rst_cell/peripheral_aresetn] $rstp
}

# ---------------------------------------------------------------- 位址與驗證
assign_bd_address
regenerate_bd_layout
validate_bd_design
save_bd_design

puts "==== Address map ===="
foreach seg [get_bd_addr_segs -of_objects [get_bd_addr_spaces processing_system7_0/Data]] {
    puts [format "  %-50s 0x%08X  range 0x%X" $seg [get_property OFFSET $seg] [get_property RANGE $seg]]
}

# ---------------------------------------------------------------- Wrapper + XDC
set bd_file [get_files $bd_name.bd]
generate_target all $bd_file
set wrapper [make_wrapper -files $bd_file -top]
add_files -norecurse $wrapper
set_property top ${bd_name}_wrapper [current_fileset]
add_files -fileset constrs_1 -norecurse "$script_dir/pynq_z2_leds.xdc"
update_compile_order -fileset sources_1

# ---------------------------------------------------------------- 合成 / 實作 / Bitstream
launch_runs synth_1 -jobs $jobs
wait_on_run synth_1
if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} { error "Synthesis failed" }

launch_runs impl_1 -to_step write_bitstream -jobs $jobs
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} { error "Implementation failed" }

# ---------------------------------------------------------------- 報告
open_run impl_1
file mkdir "$out_dir/reports"
report_utilization               -file "$out_dir/reports/utilization.rpt"
report_utilization -hierarchical -file "$out_dir/reports/utilization_hier.rpt"
report_timing_summary            -file "$out_dir/reports/timing_summary.rpt"
report_power                     -file "$out_dir/reports/power.rpt"

set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
puts "Worst Negative Slack (setup): $wns ns"
if {$wns < 0} { puts "WARNING: 時序未收斂（WNS < 0），bitstream 可能不穩定！" }

# ---------------------------------------------------------------- 複製 .bit / .hwh
set impl_dir [get_property DIRECTORY [get_runs impl_1]]
file copy -force "$impl_dir/${bd_name}_wrapper.bit" "$out_dir/$bd_name.bit"

set hwh ""
foreach cand [list \
        "$proj_dir/$proj_name.gen/sources_1/bd/$bd_name/hw_handoff/$bd_name.hwh" \
        "$proj_dir/$proj_name.srcs/sources_1/bd/$bd_name/hw_handoff/$bd_name.hwh"] {
    if {[file exists $cand]} { set hwh $cand; break }
}
if {$hwh eq ""} {
    set found [glob -nocomplain -directory $proj_dir -types f */sources_1/bd/$bd_name/hw_handoff/$bd_name.hwh]
    set hwh [lindex $found 0]
}
if {$hwh eq ""} { error "找不到 $bd_name.hwh" }
file copy -force $hwh "$out_dir/$bd_name.hwh"

# HLS 合成報告也一起複製，方便效能比較
set hls_rpt "$root_dir/build/hls/skin_seg_prj/solution1/syn/report/skin_seg_csynth.rpt"
if {[file exists $hls_rpt]} { file copy -force $hls_rpt "$out_dir/reports/skin_seg_csynth.rpt" }

puts ""
puts "========================================================"
puts " Overlay ready:"
puts "   $out_dir/$bd_name.bit"
puts "   $out_dir/$bd_name.hwh"
puts "   $out_dir/reports/"
puts " 把整個 pynq/ 資料夾（含 overlay/）複製到 PYNQ-Z2。"
puts "========================================================"
exit 0

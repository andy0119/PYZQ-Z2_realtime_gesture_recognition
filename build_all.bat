@echo off
REM ==========================================================================
REM  build_all.bat  --  Windows one-click build: Vitis HLS -> Vivado -> overlay\gesture.bit/.hwh
REM  Edit XILINX_ROOT to match your install. Keep the project in a short path, e.g. C:\pg\pynq_gesture_fpga
REM ==========================================================================
setlocal
set XILINX_ROOT=C:\Xilinx
set HLS_SETTINGS=%XILINX_ROOT%\Vitis_HLS\2020.2\settings64.bat
set VIVADO_SETTINGS=%XILINX_ROOT%\Vivado\2020.2\settings64.bat

cd /d %~dp0

if not exist "%HLS_SETTINGS%" ( echo [ERROR] not found: %HLS_SETTINGS% & goto :fail )
if not exist "%VIVADO_SETTINGS%" ( echo [ERROR] not found: %VIVADO_SETTINGS% & goto :fail )

echo ===== [1/2] Vitis HLS : csim + csynth + export IP =====
call "%HLS_SETTINGS%"
call vitis_hls -f hls\run_hls.tcl
if errorlevel 1 ( echo [ERROR] HLS failed, see vitis_hls.log & goto :fail )
if not exist "build\hls\skin_seg_prj\solution1\impl\ip\component.xml" ( echo [ERROR] HLS IP was not exported, see vitis_hls.log & goto :fail )

echo ===== [2/2] Vivado : block design + bitstream =====
call "%VIVADO_SETTINGS%"
call vivado -mode batch -nojournal -log build\vivado_build.log -source vivado\build_overlay.tcl
if errorlevel 1 ( echo [ERROR] Vivado failed, see build\vivado_build.log & goto :fail )

echo.
echo Done. Copy the overlay\ folder into the pynq folder on the board.
pause
exit /b 0

:fail
pause
exit /b 1

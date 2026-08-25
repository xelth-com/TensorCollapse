@echo off
REM ---------------------------------------------------------------------------
REM run_sim.bat -- headless RTL-vs-golden regression (cmd.exe wrapper).
REM
REM Usage:  run_sim.bat [questa|modelsim]
REM
REM Same flow as run_sim.sh: golden self-test -> vectors -> vlog/vsim -> compare.
REM ---------------------------------------------------------------------------
setlocal enabledelayedexpansion
cd /d "%~dp0"

if "%LIBERO_ROOT%"=="" set "LIBERO_ROOT=C:\Microchip\Libero_SoC_2026.1\Libero_SoC"
if "%MSCC_LICENSE_FILE%"=="" set "MSCC_LICENSE_FILE=C:\Users\Dmytro\flexlm\License.dat"

REM Uncounted node-locked license: no daemon needed, tools read the file.
REM Questa 2025.3 uses Siemens SALT licensing -> SALT_LICENSE_SERVER.
set "LM_LICENSE_FILE=%MSCC_LICENSE_FILE%"
set "SNPSLMD_LICENSE_FILE=%MSCC_LICENSE_FILE%"
set "MGLS_LICENSE_FILE=%MSCC_LICENSE_FILE%"
set "SALT_LICENSE_SERVER=%MSCC_LICENSE_FILE%"

set "SIM=%~1"
if "%SIM%"=="" set "SIM=questa"
if /i "%SIM%"=="questa"   set "SIMBIN=%LIBERO_ROOT%\QuestaSim_Pro\win64"
if /i "%SIM%"=="modelsim" set "SIMBIN=%LIBERO_ROOT%\ModelSim_Pro\win32acoem"
if "%SIMBIN%"=="" echo first arg must be questa or modelsim & exit /b 2

if "%PYTHON%"=="" set "PYTHON=python"

echo === [1/4] golden model self-test
"%PYTHON%" golden\sinc3_model.py selftest || exit /b 1

echo === [1b/4] golden model vs closed-form CIC transfer function
"%PYTHON%" golden\cic_closed_form.py || exit /b 1

echo === [2/4] generating vectors
del /q vectors\*_rtl_out.txt 2>nul
"%PYTHON%" golden\sinc3_model.py gen || exit /b 1

echo === [3/4] compiling + simulating with %SIM%
if exist sim\work rmdir /s /q sim\work
if not exist sim mkdir sim
pushd sim
"%SIMBIN%\vlib.exe" work >nul || (popd & exit /b 1)
popd
"%SIMBIN%\vlog.exe" -work sim\work rtl\sinc3.v tb\tb_sinc3.v > sim\vlog.log 2>&1
if errorlevel 1 (type sim\vlog.log & echo VLOG FAILED & exit /b 1)

for /f "usebackq tokens=1,2" %%a in ("vectors\cases.txt") do (
    set "GAPS=0"
    if "%%a"=="prbs" set "GAPS=2"
    if "%%a"=="osr32_dc" set "GAPS=2"
    echo     %%a  OSR=%%b  gaps=!GAPS!
    "%SIMBIN%\vsim.exe" -c -quiet -work sim\work -GOSR=%%b ^
        "+CASE=%%a" "+VECDIR=vectors" "+GAPS=!GAPS!" ^
        -do "run -all; quit -f" tb_sinc3 > "sim\%%a.log" 2>&1
)

echo === [4/4] bit-exact compare
"%PYTHON%" golden\sinc3_model.py compare
if errorlevel 1 (echo SINC3_SIM_FAIL & exit /b 1)
echo SINC3_SIM_OK
endlocal

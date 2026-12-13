@echo off
title 雨花药房自动排班系统 - 单机版
cd /d "%~dp0"

set PORT=8765

netstat -ano | findstr ":%PORT%" | findstr LISTENING >nul 2>&1
if not errorlevel 1 goto RUNNING

set "PY=C:\Python314\python.exe"
if not exist "%PY%" (
  for /f "delims=" %%i in ('where python 2^>nul') do (
    set "PY=%%i"
    goto FOUND
  )
  echo [错误] 未找到 Python，请先安装 Python 3.10 及以上版本。
  pause
  exit /b 1
)
:FOUND

echo ============================================
echo   雨花药房自动排班系统 v1.1.0（单机版）
echo   地址：http://127.0.0.1:%PORT%
echo   24 人到岗 / 27 个岗位 / 5 个模块
echo   关闭本窗口即停止服务
echo ============================================
echo.

start "" /min cmd /c "timeout /t 2 >nul & start http://127.0.0.1:%PORT%"
"%PY%" server.py --port %PORT%

echo.
echo 服务已停止。
pause
exit /b 0

:RUNNING
echo ============================================
echo   服务已在运行，正在打开页面……
echo   地址：http://127.0.0.1:%PORT%
echo   如需重启，请先关闭已有的命令行窗口
echo ============================================
start "" http://127.0.0.1:%PORT%
timeout /t 2 >nul
exit /b 0

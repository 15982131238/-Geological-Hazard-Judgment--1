@echo off
chcp 65001 >nul
title 地灾隐患智能判断系统 - 服务
cd /d "%~dp0"

echo ========================================
echo   地灾隐患智能判断系统
echo ========================================
echo.

REM 检查服务是否已运行
netstat -ano | findstr ":1003 " | findstr LISTENING >nul 2>&1
if %errorlevel%==0 (
    echo 服务已在运行，直接打开浏览器...
    start "" "http://127.0.0.1:1003/"
    timeout /t 2 /nobreak >nul
    exit /b 0
)

echo 正在启动服务（端口 1003，网页与识别同服务）...
echo.
echo   访问地址： http://127.0.0.1:1003/
echo.
echo 首次启动需等待约 10 秒加载知识库，请勿关闭本窗口。
echo 关闭本窗口即停止服务。
echo ----------------------------------------------------------------
echo.

REM 5 秒后自动打开浏览器
start "" cmd /c "timeout /t 6 /nobreak >nul && start http://127.0.0.1:1003/"

python 13_backend\run_server.py
pause

@echo off
chcp 65001 >nul
title 停止地质灾害识别服务

echo 正在停止地质灾害识别服务（端口 1003）...
set "found=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":1003 " ^| findstr LISTENING') do (
    taskkill /PID %%a /F >nul 2>&1
    set "found=1"
)
if "%found%"=="0" (
    echo 服务未在运行。
) else (
    echo 服务已停止。
)
timeout /t 2 /nobreak >nul

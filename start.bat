@echo off
chcp 65001 >nul 2>&1
title 学术论文筛选系统 - 启动中...

echo ============================================
echo   学术论文智能筛选系统 - 一键启动
echo ============================================
echo.

:: ---------- 定位项目根目录 ----------
cd /d "%~dp0"

:: ---------- 清理残留进程 ----------
echo [1/4] 清理旧进程...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8000 " ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>&1
)
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":7860 " ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>&1
)
timeout /t 1 /nobreak >nul
echo     端口 8000, 7860 已清理
echo.

:: ---------- 检测 uv ----------
echo [2/4] 检测 uv...
where uv >nul 2>&1
if errorlevel 1 (
    echo     未检测到 uv，请先安装：pip install uv
    echo.
    pause
    exit /b 1
)
echo     已检测到 uv
echo.

:: ---------- 启动后端 ----------
echo [3/4] 启动后端服务 (端口 8000)...
start /b "" uv run python "V2\run_backend.py" >nul 2>&1
timeout /t 3 /nobreak >nul
echo     后端已启动
echo.

:: ---------- 启动前端 ----------
echo [4/4] 启动前端界面 (端口 7860)...
start /b "" uv run python "V2\run_frontend.py" >nul 2>&1
timeout /t 3 /nobreak >nul
echo     前端已启动
echo.

:: ---------- 完成 ----------
echo ============================================
echo   启动完成!
echo   前端地址: http://127.0.0.1:7860
echo   后端地址: http://127.0.0.1:8000
echo ============================================
echo.
echo   按任意键打开浏览器并保持窗口运行...
echo   关闭此窗口将停止所有服务
pause >nul

start http://127.0.0.1:7860

echo.
echo   服务运行中, 关闭此窗口可停止所有服务...
echo   按 Ctrl+C 或直接关闭窗口退出
cmd /k

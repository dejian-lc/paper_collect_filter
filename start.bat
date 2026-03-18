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

:: ---------- 检测虚拟环境 ----------
echo [2/4] 检测 Python 虚拟环境...
if exist ".venv\Scripts\python.exe" (
    set "PYTHON=.venv\Scripts\python.exe"
    echo     使用虚拟环境: .venv
) else if exist "venv\Scripts\python.exe" (
    set "PYTHON=venv\Scripts\python.exe"
    echo     使用虚拟环境: venv
) else (
    set "PYTHON=python"
    echo     未找到虚拟环境, 使用系统 Python
)
echo.

:: ---------- 启动后端 ----------
echo [3/4] 启动后端服务 (端口 8000)...
start /b "" "%PYTHON%" "V2\run_backend.py" >nul 2>&1
timeout /t 3 /nobreak >nul
echo     后端已启动
echo.

:: ---------- 启动前端 ----------
echo [4/4] 启动前端界面 (端口 7860)...
start /b "" "%PYTHON%" "V2\run_frontend.py" >nul 2>&1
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

# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    学术论文智能筛选系统 - 一键启动脚本 (PowerShell)
.DESCRIPTION
    自动清理旧进程 → 启动后端 → 启动前端 → 打开浏览器
    关闭脚本窗口即可停止所有服务
#>

$ErrorActionPreference = "SilentlyContinue"
$Host.UI.RawUI.WindowTitle = "学术论文筛选系统"

Write-Host ""
Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  学术论文智能筛选系统 - 一键启动" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

# ---------- 定位项目根目录 ----------
Set-Location $PSScriptRoot

# ---------- 清理残留进程 ----------
Write-Host "[1/4] 清理旧进程..." -ForegroundColor Yellow
Get-NetTCPConnection -LocalPort 8000, 7860 -ErrorAction SilentlyContinue |
    Select-Object -Property OwningProcess -Unique |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1
Write-Host "      端口 8000, 7860 已清理" -ForegroundColor Green
Write-Host ""

# ---------- 检测虚拟环境 ----------
Write-Host "[2/4] 检测 Python 虚拟环境..." -ForegroundColor Yellow
$PythonExe = $null
if (Test-Path ".venv\Scripts\python.exe") {
    $PythonExe = (Resolve-Path ".venv\Scripts\python.exe").Path
    Write-Host "      使用虚拟环境: .venv" -ForegroundColor Green
} elseif (Test-Path "venv\Scripts\python.exe") {
    $PythonExe = (Resolve-Path "venv\Scripts\python.exe").Path
    Write-Host "      使用虚拟环境: venv" -ForegroundColor Green
} else {
    $PythonExe = "python"
    Write-Host "      未找到虚拟环境, 使用系统 Python" -ForegroundColor DarkYellow
}
Write-Host ""

# ---------- 启动后端 ----------
Write-Host "[3/4] 启动后端服务 (端口 8000)..." -ForegroundColor Yellow
$backendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList "V2\run_backend.py" `
    -WorkingDirectory $PSScriptRoot `
    -WindowStyle Hidden `
    -PassThru
Start-Sleep -Seconds 3

# 健康检查
$healthy = $false
for ($i = 0; $i -lt 5; $i++) {
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/health" -TimeoutSec 3
        if ($resp.status -eq "ok") { $healthy = $true; break }
    } catch {}
    Start-Sleep -Seconds 1
}
if ($healthy) {
    Write-Host "      后端已启动 (PID: $($backendProc.Id))" -ForegroundColor Green
} else {
    Write-Host "      后端可能未就绪, 请检查日志" -ForegroundColor Red
}
Write-Host ""

# ---------- 启动前端 ----------
Write-Host "[4/4] 启动前端界面 (端口 7860)..." -ForegroundColor Yellow
$frontendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList "V2\run_frontend.py" `
    -WorkingDirectory $PSScriptRoot `
    -WindowStyle Hidden `
    -PassThru
Start-Sleep -Seconds 4

# 前端检查
$frontReady = $false
for ($i = 0; $i -lt 5; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:7860" -TimeoutSec 3 -UseBasicParsing
        if ($r.StatusCode -eq 200) { $frontReady = $true; break }
    } catch {}
    Start-Sleep -Seconds 1
}
if ($frontReady) {
    Write-Host "      前端已启动 (PID: $($frontendProc.Id))" -ForegroundColor Green
} else {
    Write-Host "      前端可能未就绪, 请稍候刷新浏览器" -ForegroundColor DarkYellow
}
Write-Host ""

# ---------- 完成 ----------
Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  启动完成!" -ForegroundColor Cyan
Write-Host "  前端地址: http://127.0.0.1:7860" -ForegroundColor White
Write-Host "  后端地址: http://127.0.0.1:8000" -ForegroundColor White
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

# 打开浏览器
Start-Process "http://127.0.0.1:7860"

Write-Host "  服务运行中..." -ForegroundColor Green
Write-Host "  按 Ctrl+C 停止服务并退出" -ForegroundColor DarkGray
Write-Host ""

# 保持运行, 退出时清理子进程
try {
    while ($true) {
        # 检查子进程是否还活着
        if ($backendProc.HasExited -and $frontendProc.HasExited) {
            Write-Host "  所有服务已退出" -ForegroundColor Red
            break
        }
        Start-Sleep -Seconds 2
    }
} finally {
    Write-Host ""
    Write-Host "  正在停止服务..." -ForegroundColor Yellow
    if (-not $backendProc.HasExited) { Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue }
    if (-not $frontendProc.HasExited) { Stop-Process -Id $frontendProc.Id -Force -ErrorAction SilentlyContinue }
    Write-Host "  服务已停止, 再见!" -ForegroundColor Green
}

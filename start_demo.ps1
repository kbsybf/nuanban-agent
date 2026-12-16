# 一键启动 暖伴 MEMORA 智能体演示服务
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "正在创建虚拟环境并安装依赖..."
    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
}

Write-Host "正在启动 暖伴 MEMORA 演示网关: http://127.0.0.1:8000" -ForegroundColor Green
.\.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000

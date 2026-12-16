# 一键将本地 main 分支推送到 https://github.com/kbsybf/nuanban-agent.git
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$repoUrl = "https://github.com/kbsybf/nuanban-agent.git"
Write-Host "准备推送本地分支 main 到 $repoUrl" -ForegroundColor Cyan
Write-Host "提示：请使用 GitHub Personal Access Token (PAT，需勾选 repo 权限)。" -ForegroundColor Yellow
$secToken = Read-Host "请输入 GitHub PAT (输入时不回显)" -AsSecureString
$bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secToken)
try {
    $token = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
} finally {
    [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}

if ([string]::IsNullOrWhiteSpace($token)) {
    Write-Error "未输入 Token，已取消推送。"
    exit 1
}

$authUrl = "https://x-access-token:$token@github.com/kbsybf/nuanban-agent.git"
try {
    wsl -u root bash -c "cd '/mnt/d/Desktop/智能体/memora_demo' && git push -u '$authUrl' main"
    if ($LASTEXITCODE -eq 0) {
        Write-Host "`n推送成功！请刷新浏览器查看 https://github.com/kbsybf/nuanban-agent" -ForegroundColor Green
    } else {
        Write-Error "推送失败，请检查 Token 权限或仓库地址。"
    }
} finally {
    # 清除临时环境变量引用，确保 remote origin 保持纯净无明文 Token
    wsl -u root bash -c "cd '/mnt/d/Desktop/智能体/memora_demo' && git remote set-url origin '$repoUrl'" | Out-Null
}

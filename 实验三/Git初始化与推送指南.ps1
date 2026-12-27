<#
.SYNOPSIS
    电竞服务订单管理系统 - Git 仓库初始化与基线推送脚本
.EXAMPLE
    .\Git初始化与推送指南.ps1 -RemoteUrl "https://github.com/<username>/esports-service-order-system.git"
#>
param(
    [Parameter(Mandatory = $false)]
    [string]$RemoteUrl = "",

    [Parameter(Mandatory = $false)]
    [string]$UserName = "YuanWeijia",

    [Parameter(Mandatory = $false)]
    [string]$UserEmail = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

Write-Host "=== 1. 环境与 Git 检查 ===" -ForegroundColor Cyan
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Error "未检测到 git 命令，请先安装 Git for Windows 并重启终端。"
}
git --version

if (-not (Test-Path ".git")) {
    git init -b main
    Write-Host "已初始化本地仓库（主分支 main）。" -ForegroundColor Green
} else {
    Write-Host "检测到已有 .git 目录，跳过初始化。" -ForegroundColor Yellow
}

# 避免中文路径被转义为八进制
git config core.quotepath false
if ($UserName) { git config user.name $UserName }
if ($UserEmail) { git config user.email $UserEmail }

Write-Host "当前仓库身份："
git config user.name
git config user.email

Write-Host "`n=== 2. 提交前测试门禁检查 ===" -ForegroundColor Cyan
py -3 -B -m unittest discover -s "实验八/app/tests" -v
if ($LASTEXITCODE -ne 0) {
    Write-Error "自动化测试未全部通过，已中止提交。"
}

Write-Host "`n=== 3. 核对忽略规则与暂存状态 ===" -ForegroundColor Cyan
git status --short

Write-Host "`n=== 4. 分批生成工程化提交记录 ===" -ForegroundColor Cyan
git add .gitignore README.md "全周期工程化追踪矩阵.md" "软件工程综合实践-九次实验开展计划书.md" "实验一" "实验二" "实验三"
if (git diff --cached --quiet) {
    Write-Host "基线文档无新增变更。" -ForegroundColor Yellow
} else {
    git commit -m "docs(baseline): 归档工程追踪基线、业务调研、方案构思与配置管理规范"
}

git add "实验四" "实验五" "实验六" "实验七"
if (-not (git diff --cached --quiet)) {
    git commit -m "docs(design): 完成需求规格、体系结构、交互原型及详细数据库设计"
}

git add "实验八" "实验九"
if (-not (git diff --cached --quiet)) {
    git commit -m "feat(app): 实现零依赖电竞服务订单系统、三层测试及实践总结归档"
}

Write-Host "`n=== 5. 提交记录核对 ===" -ForegroundColor Cyan
git log --oneline -n 5

if ($RemoteUrl) {
    Write-Host "`n=== 6. 关联远端并推送 ===" -ForegroundColor Cyan
    $existingRemote = git remote 2>$null
    if ($existingRemote -contains "origin") {
        git remote set-url origin $RemoteUrl
    } else {
        git remote add origin $RemoteUrl
    }
    git remote -v
    git push -u origin main
    Write-Host "`n推送完成！可保存上述 git log 短号与 GitHub 仓库主页截图至 实验三/ 归档。" -ForegroundColor Green
} else {
    Write-Host "`n未传入 -RemoteUrl，已完成本地仓库初始化与分批提交。" -ForegroundColor Yellow
    Write-Host "创建 GitHub 仓库后可执行："
    Write-Host "  git remote add origin <你的仓库URL>"
    Write-Host "  git push -u origin main"
}

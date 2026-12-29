$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$venv = '.\.venv\Scripts\python.exe'

function Install-Tool([string]$Id) {
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw "未找到 winget。请从 Microsoft Store 安装或更新「应用安装程序」，或手动安装 $Id 后重试。"
    }
    Write-Host "正在通过 winget 安装 $Id ..."
    & winget.exe install --id $Id --exact --source winget --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw "安装 $Id 失败，错误码：$LASTEXITCODE。请检查上方提示。" }
    # Refresh this process after winget changes PATH. Keep any terminal-specific paths.
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + $env:Path
}

function Find-Python {
    # A rejected Python candidate can write to stderr on Windows PowerShell 5.1.
    $ErrorActionPreference = 'Continue'
    $candidates = @($venv)
    $candidates += @(Get-Command python.exe -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\python.exe' } |
        ForEach-Object { $_.Source })
    $candidates += "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
    $candidates += "$env:ProgramFiles\Python313\python.exe"
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) { $candidates += $launcher.Source }
    foreach ($exe in $candidates) {
        if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { continue }
        $argsList = @()
        if ($exe -like '*\py.exe') { $argsList += '-3' }
        $path = & $exe @argsList -c 'import sys, tkinter, venv, ensurepip; sys.exit(1) if sys.version_info < (3,10) else print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $path) { return $path }
    }
}

try {
    Write-Host '[1/5] 检查 Python 和图形界面组件...'
    $python = Find-Python
    if (-not $python) {
        Install-Tool 'Python.Python.3.13'
        $python = Find-Python
    }
    if (-not $python) { throw '找不到带有 tkinter 和 venv 的 Python 3.10+，请检查 Python 安装。' }
    Write-Host "Python: $python"

    Write-Host '[2/5] 检查系统浏览器（优先使用 Edge，未找到时使用 Chrome，不下载浏览器）...'
    & $python -m xiaoe_scraper.browser
    if ($LASTEXITCODE -ne 0) { throw '未找到 Edge 或 Chrome，请检查安装位置或将浏览器所在目录加入 PATH。' }

    Write-Host '[3/5] 检查 FFmpeg...'
    if (-not (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue)) {
        Install-Tool 'Gyan.FFmpeg'
    }
    if (-not (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue)) {
        throw '未找到 ffmpeg.exe，请确认其目录已加入 PATH，重新打开安装脚本。'
    }
    $ffmpegInfo = & ffmpeg.exe -version
    if ($LASTEXITCODE -ne 0) { throw 'FFmpeg 无法正常运行，请检查安装。' }
    Write-Host $ffmpegInfo[0]
    if ($ffmpegInfo[0] -match '^ffmpeg version n?([0-9]+)\.' -and [int]$Matches[1] -lt 4) {
        throw 'FFmpeg 版本过低，请更新至 4.0 或更高版本后重试。'
    }

    Write-Host '[4/5] 准备项目虚拟环境并安装依赖...'
    if (-not (Test-Path -LiteralPath $venv)) {
        & $python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw '创建 .venv 失败，请检查目录写入权限。' }
    }
    & $venv -c 'import sys, tkinter; sys.exit(0 if sys.prefix != sys.base_prefix and sys.version_info >= (3,10) else 1)'
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path '.\.venv\Scripts\pythonw.exe')) {
        throw '已有 .venv 无法使用。请关闭下载器，将 .venv 重命名为备份后重新运行。'
    }
    & $venv -m pip install -e .
    if ($LASTEXITCODE -ne 0) { throw 'Python 依赖安装失败，请检查网络及上方 pip 提示。' }

    Write-Host '[5/5] 验证安装...'
    & $venv -m pip check
    if ($LASTEXITCODE -ne 0) { throw '依赖检查失败。' }
    & $venv -c 'from xiaoe_scraper import gui, cli; print(*gui.find_browser())'
    if ($LASTEXITCODE -ne 0) { throw '下载器加载失败。' }
    Write-Host '安装完成！请双击「启动下载器.bat」。' -ForegroundColor Green
    exit 0
} catch {
    Write-Host "安装失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

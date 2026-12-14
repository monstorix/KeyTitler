<#
KeyTitler 键幕 · Windows 一键安装

双击 install.cmd，或在 PowerShell 里跑：

    powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1

做什么：

  1. 找一个 Python 3.10+（没有就提示怎么装）；
  2. 在 %LOCALAPPDATA%\KeyTitler\venv 建虚拟环境，装 PySide6 与 numpy；
  3. 把打轴台（timing\）和渲染资产（io.github.monstorix.keytitler\）复制到
     %LOCALAPPDATA%\KeyTitler\app；
  4. 写启动脚本，建开始菜单快捷方式「KeyTitler 键幕」；
  5. 插件复制到 Kinoklip 的用户插件目录（%APPDATA%\kinoklip\Kinoklip\plugins，
     KK_PLUGIN_USER_DIR 可改）；
  6. 检查 ffmpeg / ffprobe / ffplay，缺了给出 winget 命令。

卸载：

    powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 -Uninstall

只删程序与快捷方式：你的 .titlefx.json 文档、用户模板、Kinoklip 工程都不动。

本文件必须以 UTF-8（带 BOM）保存，Windows PowerShell 5.1 才能正确读中文。
#>
param(
    [switch]$Uninstall,
    [switch]$SkipPlugin,
    [switch]$SkipDeps,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$AppData = if ($env:APPDATA) { $env:APPDATA } else { Join-Path $env:USERPROFILE "AppData\Roaming" }
$LocalAppData = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $env:USERPROFILE "AppData\Local" }
$Prefix = Join-Path $LocalAppData "KeyTitler"
$AppDir = Join-Path $Prefix "app"
$Venv = Join-Path $Prefix "venv"
$TimingDir = Join-Path $AppDir "timing"
$PluginDir = Join-Path $AppDir "io.github.monstorix.keytitler"
$Launcher = Join-Path $Prefix "keytitler-timing.cmd"
$ConsoleLauncher = Join-Path $Prefix "keytitler-timing-console.cmd"
$StartMenu = Join-Path $AppData "Microsoft\Windows\Start Menu\Programs"
$Shortcut = Join-Path $StartMenu "KeyTitler 键幕.lnk"

function Say($text = "") {
    Write-Host $text
}

function Copy-Tree($source, $target) {
    if (-not (Test-Path $source)) { throw "缺少 $source" }
    if (Test-Path $target) { Remove-Item -Recurse -Force $target }
    Copy-Item -Recurse -Force $source $target
    Get-ChildItem -Path $target -Recurse -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -eq "__pycache__" } |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}

function Find-Python {
    # 依次试 -Python 参数、python、py -3；微软商店的占位 python 会被跳过。
    $candidates = @()
    if ($Python) { $candidates += @{ Exe = $Python; Args = @() } }
    $candidates += @{ Exe = "python"; Args = @() }
    $candidates += @{ Exe = "py"; Args = @("-3") }
    foreach ($candidate in $candidates) {
        $exe = $candidate.Exe
        $extra = @($candidate.Args)
        $command = Get-Command $exe -ErrorAction SilentlyContinue
        if (-not $command) { continue }
        # 微软商店的占位 python：执行会跳商店，拿不到版本。
        if ($command.Source -like "*\WindowsApps\*") { continue }
        $version = $null
        try {
            $version = (& $exe @extra -c "import sys;sys.stdout.write('%d.%d' % sys.version_info[:2])" 2>$null)
        } catch { continue }
        if ($LASTEXITCODE -ne 0 -or -not $version) { continue }
        $parts = ("$version").Trim().Split(".")
        if ($parts.Count -lt 2) { continue }
        $major = [int]$parts[0]
        $minor = [int]$parts[1]
        if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 10)) {
            Say "跳过 $exe：版本 $version 太旧（要 3.10+）"
            continue
        }
        return $candidate
    }
    return $null
}

function Invoke-Uninstall {
    foreach ($item in @($AppDir, (Join-Path $Prefix "keytitler.ico"))) {
        if (Test-Path $item) { Remove-Item -Recurse -Force $item }
    }
    foreach ($item in @($Launcher, $ConsoleLauncher, $Shortcut)) {
        if (Test-Path $item) { Remove-Item -Force $item }
    }
    Say "已删除程序与快捷方式。"
    Say "虚拟环境还在 $Venv（重装可复用）；不要了就：Remove-Item -Recurse '$Venv'"
    Say "你的 .titlefx.json 文档、用户模板与 Kinoklip 工程没有被碰。"
}

Say "KeyTitler 键幕 · Windows 安装"
Say ""

if ($Uninstall) {
    Invoke-Uninstall
    return
}

if (-not (Test-Path (Join-Path $Root "timing"))) {
    throw "这个脚本要在 KeyTitler 包里的 install\ 目录下运行（找不到 $Root\timing）"
}

# ---- 1. Python ----
$python = Find-Python
if (-not $python) {
    Say "没找到 Python 3.10 或更新版本。先装一个（任选其一）："
    Say "    winget install Python.Python.3.12"
    Say "    https://www.python.org/downloads/windows/"
    Say "装的时候勾上「Add python.exe to PATH」，然后重开一个窗口再跑一次本脚本。"
    exit 1
}
$pyExe = $python.Exe
$pyArgs = $python.Args
Say "Python：$pyExe $($pyArgs -join ' ')"

# ---- 2. 虚拟环境与依赖 ----
$venvPython = Join-Path $Venv "Scripts\python.exe"
$venvPythonw = Join-Path $Venv "Scripts\pythonw.exe"
if (-not (Test-Path $venvPython)) {
    Say "创建虚拟环境：$Venv"
    & $pyExe @pyArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) { throw "创建虚拟环境失败（看上面的报错）" }
}
if ($SkipDeps) {
    Say "跳过依赖安装（-SkipDeps）"
} else {
    Say "安装依赖 PySide6 / numpy（第一次要下载几十 MB）…"
    & $venvPython -m pip install --disable-pip-version-check --quiet --upgrade pip
    & $venvPython -m pip install --disable-pip-version-check --quiet PySide6 numpy
    if ($LASTEXITCODE -ne 0) { throw "pip 安装失败：检查网络或代理后再跑一次" }
}
& $venvPython -c "import PySide6, numpy" 2>$null
if ($LASTEXITCODE -ne 0) {
    Say "提醒：PySide6 / numpy 还没装好，程序现在还起不来（可加 -SkipDeps 后再手动装）。"
}

# ---- 3. 程序与渲染资产 ----
Say "复制程序到：$AppDir"
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
Copy-Tree (Join-Path $Root "timing") $TimingDir
Copy-Tree (Join-Path $Root "io.github.monstorix.keytitler") $PluginDir

# ---- 4. 启动脚本与快捷方式 ----
$launcherText = @"
@echo off
rem Generated by KeyTitler install.ps1 (reinstalling overwrites this file)
set "PYTHONPATH=$TimingDir;%PYTHONPATH%"
cd /d "$TimingDir"
start "" "$venvPythonw" -m titlefx_timing %*
"@
Set-Content -Path $Launcher -Value $launcherText -Encoding OEM
$consoleText = @"
@echo off
rem Generated by KeyTitler install.ps1 (reinstalling overwrites this file)
set "PYTHONPATH=$TimingDir;%PYTHONPATH%"
cd /d "$TimingDir"
"$venvPython" -m titlefx_timing %*
if errorlevel 1 pause
"@
Set-Content -Path $ConsoleLauncher -Value $consoleText -Encoding OEM

$icon = Join-Path $Prefix "keytitler.ico"
$sourceIcon = Join-Path $Root "install\keytitler.ico"
if (Test-Path $sourceIcon) { Copy-Item -Force $sourceIcon $icon }

New-Item -ItemType Directory -Force -Path $StartMenu | Out-Null
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($Shortcut)
$link.TargetPath = $venvPythonw
$link.Arguments = "-m titlefx_timing"
$link.WorkingDirectory = $TimingDir
$link.Description = "字幕打轴、图文编排与发布"
if (Test-Path $icon) { $link.IconLocation = "$icon,0" }
$link.Save()

# ---- 5. 插件 ----
if ($SkipPlugin) {
    Say "跳过插件安装（-SkipPlugin）"
} else {
    $pluginRoot = $env:KK_PLUGIN_USER_DIR
    if (-not $pluginRoot) { $pluginRoot = Join-Path $AppData "kinoklip\Kinoklip\plugins" }
    New-Item -ItemType Directory -Force -Path $pluginRoot | Out-Null
    Copy-Tree $PluginDir (Join-Path $pluginRoot "io.github.monstorix.keytitler")
    Say "插件已复制到：$pluginRoot\io.github.monstorix.keytitler"
}

# ---- 6. FFmpeg ----
$missing = @()
foreach ($tool in @("ffmpeg", "ffprobe", "ffplay")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { $missing += $tool }
}
if ($missing.Count -gt 0) {
    Say ""
    Say "提醒：没找到 $($missing -join '、')（波形、试听与拼声音都要 FFmpeg）。装一下："
    Say "    winget install Gyan.FFmpeg"
    Say "装完重开一个窗口（PATH 才会刷新），或把 ffmpeg.exe 所在目录加进 PATH。"
}

Say ""
Say "装好了。"
Say "  启动：开始菜单搜「KeyTitler 键幕」；或双击 $Launcher"
Say "  出问题：双击 $ConsoleLauncher 看报错"
Say "  连 Kinoklip：Preferences > System > Local Control 打开，窗口别关"
Say "  插件生效：Kinoklip 的 Preferences > Plugins 按 Reload"
Say "  更新：重新跑一次本脚本（覆盖程序，保留配置与文档）"

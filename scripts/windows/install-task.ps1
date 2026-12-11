# ============================================================
#  Register / inspect / remove the "daily review mail" Windows
#  scheduled task.
#
#  Usage (PowerShell, from anywhere):
#      .\scripts\windows\install-task.ps1              # use send_time from config.json
#      .\scripts\windows\install-task.ps1 -Time 06:50  # override the time
#      .\scripts\windows\install-task.ps1 -AddShortcut # also create desktop shortcuts
#      .\scripts\windows\install-task.ps1 -Status      # task state + recent log
#      .\scripts\windows\install-task.ps1 -Remove      # delete the task
# ============================================================
param(
    [string]$Time = "",
    [string]$TaskName = "CET4-Word-Review",
    [switch]$Remove,
    [switch]$Status,
    [switch]$AddShortcut
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Script = Join-Path $Root "vocab.py"
$Config = Join-Path $Root "config.json"

function Get-Cfg {
    if (Test-Path $Config) { return Get-Content $Config -Raw -Encoding UTF8 | ConvertFrom-Json }
    return $null
}

# ---------------------------------------------------------- -Status
if ($Status) {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $task) { Write-Host "任务 $TaskName 尚未注册。" -ForegroundColor Yellow }
    else {
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Host "任务名   : $TaskName"
        Write-Host "状态     : $($task.State)"
        Write-Host "下次运行 : $($info.NextRunTime)"
        Write-Host "上次运行 : $($info.LastRunTime)  (结果码 $($info.LastTaskResult))"
        Write-Host "执行命令 : $($task.Actions[0].Execute) $($task.Actions[0].Arguments)"
    }
    $log = Join-Path $Root "logs\daily.log"
    if (Test-Path $log) {
        Write-Host "`n---- 最近 25 行日志 ----" -ForegroundColor Cyan
        Get-Content $log -Tail 25 -Encoding UTF8
    }
    return
}

# ---------------------------------------------------------- -Remove
if ($Remove) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "已删除计划任务 $TaskName" -ForegroundColor Green
    } else {
        Write-Host "任务 $TaskName 本来就不存在。" -ForegroundColor Yellow
    }
    $desktop = [Environment]::GetFolderPath("Desktop")
    foreach ($name in "四级单词-立即复习.lnk", "四级单词-放单词的文件夹.lnk",
                      "四级单词-录单词.lnk", "四级单词-回执.lnk") {
        $lnk = Join-Path $desktop $name
        if (Test-Path $lnk) { Remove-Item $lnk -Force; Write-Host "已删除快捷方式 $name" }
    }
    return
}

# ---------------------------------------------------------- 找 Python
$pyw = $null
foreach ($name in "pythonw.exe", "python.exe") {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { $pyw = $cmd.Source; break }
}
if (-not $pyw) { throw "找不到 Python，请先安装 Python 3.10+ 并勾选 Add to PATH。" }
if (-not (Test-Path $Script)) { throw "找不到 $Script" }

# ---------------------------------------------------------- 定时间
if (-not $Time) {
    $cfg = Get-Cfg
    if ($cfg -and $cfg.send_time) { $Time = $cfg.send_time } else { $Time = "07:30" }
}
try { $null = [datetime]::ParseExact($Time, "HH:mm", $null) }
catch { throw "时间格式应为 HH:mm，例如 07:30（收到的是 '$Time'）" }

# ---------------------------------------------------------- 注册
# 三重触发，确保「电脑睡了一整夜 / 关机错过时间」也能补发：
#   ① 每天 $Time，并且每 20 分钟重试一次，持续 15 小时
#   ② 用户登录时（+2 分钟）
#   ③ 解锁屏幕时
# 程序内部有「一天只发一次」的保护，触发多次也不会重复发邮件。
$action = New-ScheduledTaskAction -Execute $pyw `
    -Argument ('"{0}" daily' -f $Script) -WorkingDirectory $Root

$trigDaily = New-ScheduledTaskTrigger -Daily -At $Time
try {
    $repetition = (New-ScheduledTaskTrigger -Once -At $Time `
        -RepetitionInterval (New-TimeSpan -Minutes 20) `
        -RepetitionDuration (New-TimeSpan -Hours 15)).Repetition
    $trigDaily.Repetition = $repetition
} catch {
    Write-Host "（提示：本机不支持重复间隔，已退化为只在 $Time 触发一次）" -ForegroundColor Yellow
}

$trigLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$trigLogon.Delay = "PT2M"

$trigUnlock = $null
try {
    $cls = Get-CimClass -Namespace Root/Microsoft/Windows/TaskScheduler `
        -ClassName MSFT_TaskSessionStateChangeTrigger -ErrorAction Stop
    $trigUnlock = New-CimInstance -CimClass $cls -ClientOnly
    $trigUnlock.Enabled = $true
    $trigUnlock.UserId = "$env:USERDOMAIN\$env:USERNAME"
    $trigUnlock.StateChange = 8      # 8 = SessionUnlock
} catch {
    Write-Host "（提示：本机不支持解锁触发器，已跳过）" -ForegroundColor Yellow
}

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew

$triggers = @($trigDaily, $trigLogon)
if ($trigUnlock) { $triggers += $trigUnlock }

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers `
    -Settings $settings -Force `
    -Description "每天早上把今天该复习的单词发到邮箱（一天只发一次）" | Out-Null

Write-Host "✅ 计划任务已注册：$TaskName" -ForegroundColor Green
Write-Host "   ① 每天 $Time 起每 20 分钟重试（电脑一醒就补发）"
Write-Host "   ② 每次登录后 2 分钟"
Write-Host "   ③ 每次解锁屏幕时"
Write-Host "   同一天只会收到一封邮件（程序内部去重）"
Write-Host "   执行：`"$pyw`" `"$Script`" daily"
Write-Host "   日志：$(Join-Path $Root 'logs\daily.log')"

$cfg = Get-Cfg
if (-not $cfg -or $cfg.auth_code -like "*填写*" -or [string]::IsNullOrWhiteSpace($cfg.auth_code)) {
    Write-Host "`n⚠️  config.json 里的 auth_code 还是占位符，现在跑会发送失败。" -ForegroundColor Yellow
    Write-Host "   请先按 README「快速开始」填好邮箱授权码。" -ForegroundColor Yellow
}

# ---------------------------------------------------------- 可选：快捷方式
if ($AddShortcut) {
    $inbox = Join-Path $Root "inbox"
    if (-not (Test-Path $inbox)) { New-Item -ItemType Directory -Path $inbox | Out-Null }
    $ws = New-Object -ComObject WScript.Shell

    $specs = @(
        @{ Name = "四级单词-立即复习"; Target = $pyw
           Args = ('"{0}" today --send' -f $Script); Work = $Root
           Desc = "立即生成并发送今天的单词复习邮件" },
        @{ Name = "四级单词-放单词的文件夹"; Target = $inbox; Args = $null; Work = $null
           Desc = "把每天背的单词写成 txt 丢进这个文件夹" },
        @{ Name = "四级单词-录单词"; Target = (Join-Path $Root "scripts\windows\import-words.bat")
           Args = $null; Work = $Root; Desc = "把 inbox 文件夹里的单词全部导入词库" },
        @{ Name = "四级单词-回执"; Target = (Join-Path $Root "scripts\windows\feedback.bat")
           Args = $null; Work = $Root; Desc = "告诉程序今天哪些单词没想起来" }
    )

    $targets = @(
        [Environment]::GetFolderPath("Desktop"),
        (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs")
    )
    foreach ($folder in $targets) {
        if (-not (Test-Path $folder)) { continue }
        foreach ($sp in $specs) {
            $lnk = Join-Path $folder ($sp.Name + ".lnk")
            $sc = $ws.CreateShortcut($lnk)
            $sc.TargetPath = $sp.Target
            if ($sp.Args) { $sc.Arguments = $sp.Args }
            if ($sp.Work) { $sc.WorkingDirectory = $sp.Work }
            $sc.Description = $sp.Desc
            $sc.Save()
            Write-Host ("   {0}  →  {1}" -f (Split-Path $folder -Leaf), $lnk)
        }
    }
    Write-Host "✅ 快捷方式已创建（桌面 + 开始菜单各一份）" -ForegroundColor Green
}

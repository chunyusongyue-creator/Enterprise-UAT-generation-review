# 在项目根目录（与 app.py、ai_main.py 同级）运行。
# 只查找并结束命令行明确指向本项目 ai_main.py / pipeline_worker.py 的 Python 进程。
# 不会清理历史 Run、Excel、审计记录，也不会关闭 Streamlit 网页进程。
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path.TrimEnd('\')
$expected = @(
    (Join-Path $root 'ai_main.py').ToLowerInvariant(),
    (Join-Path $root 'src\uat_chat\pipeline_worker.py').ToLowerInvariant()
)
function Get-ProjectUatProcesses {
    $items = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe' OR Name='py.exe'")
    @($items | Where-Object {
        $command = ([string]$_.CommandLine).Replace('/', '\').ToLowerInvariant()
        $matchesThisProject = $false
        foreach ($path in $expected) {
            if ($command.Contains($path)) { $matchesThisProject = $true; break }
        }
        $matchesThisProject
    })
}
Write-Host "项目路径：$root"
try { $running = @(Get-ProjectUatProcesses) }
catch { Write-Host "无法读取进程列表：$($_.Exception.Message)"; exit 1 }
if ($running.Count -eq 0) { Write-Host '未发现属于此项目的 UAT 生成进程。'; exit 0 }
Write-Host '准备终止以下属于本项目的生成任务（含其子进程）：'
$running | Select-Object ProcessId, ParentProcessId, CommandLine | Format-List
$answer = Read-Host '请输入 YES 确认终止；输入其他内容取消'
if ($answer -cne 'YES') { Write-Host '已取消，未终止任何进程。'; exit 0 }
foreach ($proc in $running) {
    Write-Host "正在结束 PID $($proc.ProcessId) 的进程树..."
    & taskkill.exe /PID $proc.ProcessId /T /F
    if ($LASTEXITCODE -ne 0) { Write-Warning "PID $($proc.ProcessId) 结束失败，taskkill 退出码 $LASTEXITCODE" }
}
Start-Sleep -Milliseconds 800
$remaining = @(Get-ProjectUatProcesses)
if ($remaining.Count -gt 0) {
    Write-Warning ('仍有本项目进程：' + (($remaining | ForEach-Object ProcessId) -join ', '))
    Write-Host '如为 Access is denied，请用管理员权限打开 PowerShell 后再次运行。'
    exit 2
}
Write-Host '已确认本项目匹配的 UAT 生成进程全部结束。请回到网页再次点击「终止所有 UAT 生成任务」以清理剩余任务标记。'

<#
เปิดเซิร์ฟเวอร์ FaceScanner เองเมื่อเปิดเครื่อง (Windows Task Scheduler)

  powershell -ExecutionPolicy Bypass -File tools\autostart.ps1 install     ติดตั้งและเปิดเลย (ต้องเปิด PowerShell แบบ Run as administrator)
  powershell -ExecutionPolicy Bypass -File tools\autostart.ps1 status      ดูสถานะ
  powershell -ExecutionPolicy Bypass -File tools\autostart.ps1 stop        หยุด (ใช้ก่อนกู้คืนข้อมูล)
  powershell -ExecutionPolicy Bypass -File tools\autostart.ps1 start       เปิดต่อ
  powershell -ExecutionPolicy Bypass -File tools\autostart.ps1 uninstall   ยกเลิก

รันด้วยบัญชี Windows ที่สั่ง install แบบสิทธิ์ปกติ ไม่ต้องล็อกอินค้าง และไม่เก็บรหัสผ่าน (S4U)
ไม่ใช้ SYSTEM เพราะโฟลเดอร์โปรเจกต์แก้ไขได้โดยบัญชีอื่นในเครื่อง
-DryRun = ตรวจค่าอย่างเดียว ไม่แก้อะไรในเครื่อง
#>
param(
    [Parameter(Mandatory = $true)][ValidateSet('install', 'uninstall', 'start', 'stop', 'status')][string]$Action,
    [int]$Port = 8000,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }  # ภาษาไทย
$TaskName = 'FaceScanner Server'
$Server = Join-Path (Split-Path -Parent $PSScriptRoot) 'server'
$Python = Join-Path $Server '.venv\Scripts\python.exe'
$Log = Join-Path $Server 'data\logs\server.log'

function Test-Admin {
    ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
function Get-PortOwner {
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique
}
function Wait-Port([bool]$Open, [int]$Seconds) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        if ([bool](Get-PortOwner) -eq $Open) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}
function Get-ServerTask { Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
function Assert-Task { if (-not (Get-ServerTask)) { Write-Host '[x] ยังไม่ได้ติดตั้ง สั่ง install ก่อน'; exit 1 } }

if ($Action -ne 'status' -and -not $DryRun -and -not (Test-Admin)) {
    Write-Host '[x] ต้องเปิด PowerShell แบบ Run as administrator'
    exit 1
}

switch ($Action) {
    'install' {
        if (-not (Test-Path $Python)) { Write-Host "[x] ไม่พบ $Python ติดตั้งเซิร์ฟเวอร์ตาม README ก่อน"; exit 1 }
        $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
        $run = New-ScheduledTaskAction -Execute $Python -WorkingDirectory $Server -Argument "-m app.serve --port $Port --log-file `"$Log`""
        # ตัวที่สองลองเปิดใหม่ทุก 5 นาที ถ้าเปิดอยู่แล้วจะไม่ทำอะไร (IgnoreNew) จึงกลับมาเองถ้าโปรแกรมล้ม
        $triggers = @(
            (New-ScheduledTaskTrigger -AtStartup),
            (New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5))
        )
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
        $opt = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
            -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
        $task = New-ScheduledTask -Action $run -Trigger $triggers -Principal $principal -Settings $opt -Description 'FaceScanner: เซิร์ฟเวอร์เช็กชื่อ'
        if ($DryRun) {
            Write-Host "[i] DryRun บัญชี: $user"
            Write-Host "[i] คำสั่ง: $($run.Execute) $($run.Arguments)"
            $task.Triggers | ForEach-Object { Write-Host "[i] trigger: $($_.CimClass.CimClassName) $($_.Repetition.Interval)" }
            Write-Host "[i] logon=$($principal.LogonType) level=$($principal.RunLevel) limit=$($opt.ExecutionTimeLimit) instances=$($opt.MultipleInstances)"
            break
        }
        if (-not (Get-ServerTask) -and (Get-PortOwner)) {
            Write-Host "[x] พอร์ต $Port มีโปรแกรมใช้อยู่ ปิดเซิร์ฟเวอร์ที่เปิดไว้ก่อนแล้วสั่งใหม่"
            exit 1
        }
        Register-ScheduledTask -TaskName $TaskName -InputObject $task -Force | Out-Null
        Start-ScheduledTask -TaskName $TaskName
        if (Wait-Port $true 30) { Write-Host "[OK] ติดตั้งแล้ว เซิร์ฟเวอร์เปิดอยู่ที่พอร์ต $Port และจะเปิดเองทุกครั้งที่เปิดเครื่อง" }
        else { Write-Host "[x] ติดตั้งแล้วแต่เซิร์ฟเวอร์ยังไม่เปิด ดู $Log"; exit 1 }
    }
    'start' {
        Assert-Task
        Enable-ScheduledTask -TaskName $TaskName | Out-Null
        Start-ScheduledTask -TaskName $TaskName
        if (Wait-Port $true 30) { Write-Host '[OK] เปิดแล้ว' } else { Write-Host "[x] ยังไม่เปิด ดู $Log"; exit 1 }
    }
    'stop' {
        Assert-Task
        Disable-ScheduledTask -TaskName $TaskName | Out-Null   # ไม่อย่างนั้นอีก 5 นาทีจะเปิดเองใหม่
        Stop-ScheduledTask -TaskName $TaskName
        if (Wait-Port $false 15) { Write-Host '[OK] หยุดแล้ว และจะไม่เปิดเองจนกว่าจะสั่ง start' }
        else { Write-Host "[x] พอร์ต $Port ยังเปิดอยู่ (process $(Get-PortOwner))"; exit 1 }
    }
    'uninstall' {
        Assert-Task
        Stop-ScheduledTask -TaskName $TaskName
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host '[OK] ยกเลิกการเปิดอัตโนมัติแล้ว ข้อมูลไม่ถูกลบ'
    }
    'status' {
        $t = Get-ServerTask
        if ($t) {
            $info = $t | Get-ScheduledTaskInfo
            Write-Host "[i] เปิดอัตโนมัติ: ติดตั้งแล้ว ($($t.State)) เริ่มล่าสุด $($info.LastRunTime)"
        } else { Write-Host '[i] เปิดอัตโนมัติ: ยังไม่ได้ติดตั้ง (ถ้าติดตั้งแล้วแต่ขึ้นแบบนี้ ให้เปิดแบบ Run as administrator)' }
        $p = Get-PortOwner
        if ($p) { Write-Host "[i] เซิร์ฟเวอร์: เปิดอยู่ที่พอร์ต $Port (process $p)" } else { Write-Host "[i] เซิร์ฟเวอร์: ไม่ได้เปิด" }
    }
}

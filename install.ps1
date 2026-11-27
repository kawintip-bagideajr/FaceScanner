# FaceScanner one-line installer
#
#   irm https://raw.githubusercontent.com/kawintip-bagideajr/FaceScanner/main/install.ps1 | iex
#
# ติดตั้งบนเครื่องเปล่าได้: ลง Python ให้เอง (เฉพาะผู้ใช้นี้ ไม่ต้องเป็นผู้ดูแลเครื่อง) ดาวน์โหลดโปรแกรม ติดตั้งส่วนประกอบ
# ดาวน์โหลดโมเดล แล้วตั้งค่าแบบถามตอบ รันซ้ำเพื่ออัปเดตได้ การตั้งค่าและข้อมูลเดิมไม่หาย
#
# ปรับได้ด้วยตัวแปรแวดล้อม: FS_HOME (ที่ติดตั้ง), FS_ROLE (all|scanner|server), FS_SRC_ZIP (ใช้ zip ในเครื่องแทน GitHub)
# สำหรับทดสอบ: FS_DESKTOP (ที่วางปุ่ม), FS_NO_BROWSER (ไม่เปิดเว็บ/ไม่ติดตั้งใบรับรอง), FS_CAMERA (ข้ามการเลือกกล้อง)

function Install-FaceScanner {
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"   # แถบความคืบหน้าของ PowerShell 5 ทำให้ดาวน์โหลดช้ามาก
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
    $env:PYTHONIOENCODING = "utf-8"

    $Repo = "kawintip-bagideajr/FaceScanner"
    $Branch = "main"
    $PyVersion = "3.11.9"
    $Root = if ($env:FS_HOME) { $env:FS_HOME } else { Join-Path $env:USERPROFILE "FaceScanner" }
    $Url = "https://localhost:8000"

    function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }
    function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
    function Fail($text) { Write-Host ""; Write-Host "[x] $text" -ForegroundColor Red; throw "FaceScanner: $text" }
    function Write-Bat($path, $body) {
        $text = "@echo off`r`nchcp 65001 >nul`r`nset PYTHONIOENCODING=utf-8`r`ncd /d `"%~dp0`"`r`n" + ($body -replace "`r?`n", "`r`n")
        [IO.File]::WriteAllText($path, $text, (New-Object Text.UTF8Encoding $false))
    }

    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  ติดตั้ง FaceScanner (ระบบเช็กชื่อด้วยใบหน้า)" -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
    Say "ติดตั้งที่: $Root"

    # ---------------------------------------------------------------- เลือกบทบาทของเครื่อง
    $role = $env:FS_ROLE
    if (-not $role) {
        Write-Host ""
        Say "เครื่องนี้จะใช้ทำอะไร" "White"
        Say "  1  ครบในเครื่องเดียว: เก็บข้อมูล + เว็บหลังบ้าน + สแกนหน้า (ต่อกล้องไว้)  <- กด Enter"
        Say "  2  เครื่องสแกนหน้าอย่างเดียว (มีเซิร์ฟเวอร์อยู่เครื่องอื่นแล้ว)"
        Say "  3  เซิร์ฟเวอร์อย่างเดียว (เก็บข้อมูล + เว็บหลังบ้าน ไม่มีกล้อง)"
        $ans = Read-Host "เลือก 1, 2 หรือ 3"
        $role = switch ($ans) { "2" { "scanner" } "3" { "server" } default { "all" } }
    }
    if ($role -notin @("all", "scanner", "server")) { Fail "FS_ROLE ต้องเป็น all, scanner หรือ server" }
    $parts = if ($role -eq "all") { @("server", "scanner") } else { @($role) }

    # ---------------------------------------------------------------- 1. Python
    Step "1/4 Python"
    function Test-Py($cmd, $pre) {
        try {
            $v = & $cmd @pre -c "import sys; print('%d.%d' % sys.version_info[:2]); sys.exit(0 if (3,10) <= sys.version_info[:2] < (3,13) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) { return $v }
        } catch {}
        return $null
    }
    $py = $null; $pyArgs = @()
    $local = Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"
    foreach ($c in @(@($local, @()), @("py", @("-3.11")), @("py", @("-3.12")), @("py", @("-3.10")), @("python", @()))) {
        if ((Get-Command $c[0] -ErrorAction SilentlyContinue) -and (Test-Py $c[0] $c[1])) { $py = $c[0]; $pyArgs = $c[1]; break }
    }
    if ($py) {
        Say "มี Python แล้ว ($(Test-Py $py $pyArgs))" "Green"
    } else {
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
        $exe = Join-Path $env:TEMP "python-$PyVersion-$arch.exe"
        Say "ดาวน์โหลด Python $PyVersion จาก python.org (ประมาณ 25 MB)"
        Invoke-WebRequest "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-$arch.exe" -OutFile $exe -UseBasicParsing
        $sig = Get-AuthenticodeSignature $exe
        if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "Python Software Foundation") {
            Remove-Item $exe -Force
            Fail "ไฟล์ติดตั้ง Python ไม่มีลายเซ็นของ Python Software Foundation ไม่ติดตั้ง"
        }
        Say "ติดตั้ง Python (เฉพาะผู้ใช้นี้ ใช้เวลา 1-2 นาที)"
        $p = Start-Process $exe -Wait -PassThru -ArgumentList "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_test=0", "Include_doc=0", "Include_launcher=0", "Shortcuts=0"
        Remove-Item $exe -Force -ErrorAction SilentlyContinue
        if ($p.ExitCode -ne 0 -or -not (Test-Path $local)) { Fail "ติดตั้ง Python ไม่สำเร็จ (รหัส $($p.ExitCode))" }
        $py = $local; $pyArgs = @()
        Say "ติดตั้ง Python แล้ว" "Green"
    }

    # ---------------------------------------------------------------- 2. ตัวโปรแกรม
    Step "2/4 ดาวน์โหลดโปรแกรม"
    $tmp = Join-Path $env:TEMP ("facescanner-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        if ($env:FS_SRC_ZIP) {
            $zip = $env:FS_SRC_ZIP
        } else {
            $zip = Join-Path $tmp "src.zip"
            Invoke-WebRequest "https://codeload.github.com/$Repo/zip/refs/heads/$Branch" -OutFile $zip -UseBasicParsing
        }
        Expand-Archive $zip -DestinationPath (Join-Path $tmp "x")
        $src = (Get-ChildItem (Join-Path $tmp "x") -Directory | Select-Object -First 1).FullName
        New-Item -ItemType Directory -Force $Root | Out-Null
        # คัดลอกทับเฉพาะไฟล์โปรแกรม config.json, data, .venv ของเดิมไม่ถูกแตะ (ไม่มีใน zip)
        foreach ($d in $parts + @("tools")) {
            if (-not (Test-Path (Join-Path $src $d))) { Fail "ไฟล์ที่ดาวน์โหลดไม่มีโฟลเดอร์ $d" }
            Copy-Item (Join-Path $src $d) $Root -Recurse -Force
        }
        Copy-Item (Join-Path $src "README.md") $Root -Force
    } finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    Say "โปรแกรมอยู่ที่ $Root" "Green"

    # ---------------------------------------------------------------- 3. ส่วนประกอบ
    Step "3/4 ติดตั้งส่วนประกอบ (ครั้งแรกใช้เวลาหลายนาที)"
    foreach ($part in $parts) {
        $app = Join-Path $Root $part
        $vpy = Join-Path $app ".venv\Scripts\python.exe"
        Say "- $part"
        if (-not (Test-Path $vpy)) {
            & $py @pyArgs -m venv (Join-Path $app ".venv")
            if ($LASTEXITCODE -ne 0) { Fail "สร้าง .venv ไม่สำเร็จ" }
        }
        & $vpy -m pip install --disable-pip-version-check -q --upgrade pip 2>$null
        & $vpy -m pip install --disable-pip-version-check -q -r (Join-Path $app "requirements.txt")
        if ($LASTEXITCODE -ne 0) { Fail "ติดตั้งส่วนประกอบไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้ววางคำสั่งเดิมอีกครั้ง" }
        if ($part -eq "scanner") {
            Say "  ดาวน์โหลดโมเดลจดจำใบหน้า (ประมาณ 40 MB)"
            Push-Location $app
            try { & $vpy -c "from facescan.vision import MODELS, ensure_model; [ensure_model(n) for n in MODELS]" } finally { Pop-Location }
            if ($LASTEXITCODE -ne 0) { Fail "ดาวน์โหลดโมเดลไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้ววางคำสั่งเดิมอีกครั้ง" }
        }
    }
    Say "ครบแล้ว" "Green"

    # ---------------------------------------------------------------- 4. ตั้งค่า
    Step "4/4 ตั้งค่า"
    $desk = if ($env:FS_DESKTOP) { $env:FS_DESKTOP } else { [Environment]::GetFolderPath("Desktop") }
    $ws = New-Object -ComObject WScript.Shell
    function Link($name, $target, $dir, $icon) {
        # WScript.Shell ใช้ชื่อไฟล์ภาษาไทยไม่ได้: สร้างด้วยชื่ออังกฤษแล้วเปลี่ยนชื่อทีหลัง
        $tmpLnk = Join-Path $desk ("fs-" + [guid]::NewGuid().ToString("N") + ".lnk")
        $l = $ws.CreateShortcut($tmpLnk)
        $l.TargetPath = $target; $l.WorkingDirectory = $dir
        if ($icon) { $l.IconLocation = $icon }
        $l.Save()
        Move-Item -LiteralPath $tmpLnk -Destination (Join-Path $desk "$name.lnk") -Force
    }
    function Web-Link() {
        [IO.File]::WriteAllText((Join-Path $desk "FaceScanner เว็บหลังบ้าน.url"), "[InternetShortcut]`r`nURL=$Url/`r`nIconFile=shell32.dll`r`nIconIndex=13`r`n")
    }
    $srv = Join-Path $Root "server"
    $scn = Join-Path $Root "scanner"

    if ($parts -contains "server") {
        $spy = Join-Path $srv ".venv\Scripts\python.exe"
        $crt = Join-Path $srv "data\tls\ca.crt"
        if (-not (Test-Path $crt)) {
            Push-Location $srv
            try { & $spy -m app.cli make-cert } finally { Pop-Location }
            if ($LASTEXITCODE -ne 0) { Fail "สร้างใบรับรอง https ไม่สำเร็จ" }
        }
        Write-Bat (Join-Path $srv "start-server.bat") "title FaceScanner Server (ห้ามปิดหน้าต่างนี้)`n.venv\Scripts\python -m app.serve`npause`n"
        Say ""
        Say "ให้เบราว์เซอร์ในเครื่องนี้เชื่อใบรับรองของเซิร์ฟเวอร์ จะได้ไม่ขึ้นหน้าเตือนว่าไม่ปลอดภัย" "White"
        Say "Windows จะถามยืนยันอีกครั้ง ให้กด Yes (ใบรับรองนี้สร้างในเครื่องนี้เอง ใช้กับเซิร์ฟเวอร์นี้เท่านั้น)"
        if (-not $env:FS_NO_BROWSER -and (Read-Host "ติดตั้งใบรับรองไหม (Y/n)") -notmatch "^[nN]") {
            try { Import-Certificate -FilePath $crt -CertStoreLocation Cert:\CurrentUser\Root | Out-Null; Say "ติดตั้งใบรับรองแล้ว" "Green" }
            catch { Say "ข้ามการติดตั้งใบรับรอง (เปิดเว็บแล้วจะขึ้นหน้าเตือน)" "Yellow" }
        }
        # เปิดเซิร์ฟเวอร์ (ถ้ายังไม่เปิด) แล้วรอให้พร้อม
        $up = $false
        try { $null = & curl.exe -sk --max-time 2 "$Url/health"; $up = ($LASTEXITCODE -eq 0) } catch {}
        if (-not $up) {
            Start-Process (Join-Path $srv "start-server.bat") -WorkingDirectory $srv -WindowStyle Minimized
            for ($i = 0; $i -lt 40 -and -not $up; $i++) {
                Start-Sleep -Milliseconds 750
                try { $null = & curl.exe -sk --max-time 2 "$Url/health"; $up = ($LASTEXITCODE -eq 0) } catch {}
            }
            if (-not $up) { Fail "เปิดเซิร์ฟเวอร์ไม่ขึ้น ดูข้อความในหน้าต่าง FaceScanner Server" }
        }
        Say "เซิร์ฟเวอร์เปิดอยู่" "Green"
    }

    if ($parts -contains "scanner") {
        $vpy = Join-Path $scn ".venv\Scripts\python.exe"
        Push-Location $scn
        try {
            if ($role -eq "all") { & $vpy setup_scanner.py --local-server $srv } else { & $vpy setup_scanner.py }
        } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { Fail "ยังตั้งค่าไม่เสร็จ วางคำสั่งเดิมอีกครั้งเพื่อทำต่อ" }
    }

    Say ""
    Say "============================================================" "Green"
    if ($role -eq "all") {
        Write-Bat (Join-Path $Root "start.bat") @"
title FaceScanner
curl -sk --max-time 2 $Url/health >nul 2>&1 && goto up
echo กำลังเปิดเซิร์ฟเวอร์...
start "FaceScanner Server" /min "%~dp0server\start-server.bat"
for /l %%i in (1,1,40) do (
  timeout /t 1 /nobreak >nul
  curl -sk --max-time 2 $Url/health >nul 2>&1 && goto up
)
echo [!] เซิร์ฟเวอร์ยังไม่ตอบ เปิดจอสแกนไปก่อน (ข้อมูลเก็บในคิว ส่งให้ทีหลัง)
:up
cd /d "%~dp0scanner"
.venv\Scripts\python run_scanner.py
if errorlevel 1 pause
"@
        Link "FaceScanner เริ่มงาน" (Join-Path $Root "start.bat") $Root "shell32.dll,137"
        Link "FaceScanner ลงทะเบียนใบหน้า" (Join-Path $scn "enroll.bat") $scn "shell32.dll,269"
        Web-Link
        Say " ติดตั้งเสร็จแล้ว บนหน้าจอ (Desktop) มีปุ่ม:" "Green"
        Say "   FaceScanner เริ่มงาน          กดทุกเช้า: เปิดเซิร์ฟเวอร์และจอสแกนในครั้งเดียว"
        Say "   FaceScanner เว็บหลังบ้าน      เช็กชื่อ นักเรียน ใบลา รายงาน ตั้งค่า"
        Say "   FaceScanner ลงทะเบียนใบหน้า   ลงทะเบียนนักเรียนด้วยกล้องเครื่องนี้"
        Say ""
        Say " ขั้นต่อไป: เปิดเว็บหลังบ้าน (กำลังเปิดให้) ตั้งบัญชีผู้ดูแล > นำเข้านักเรียน > ตั้งเวลาเช็กชื่อ"
        if (-not $env:FS_NO_BROWSER) { Start-Process "$Url/" }
    } elseif ($role -eq "server") {
        Link "FaceScanner เซิร์ฟเวอร์" (Join-Path $srv "start-server.bat") $srv "shell32.dll,15"
        Web-Link
        $ips = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notmatch "^(127|169\.254)\." }).IPAddress -join ", "
        Say " ติดตั้งเสร็จแล้ว เซิร์ฟเวอร์เปิดอยู่ (หน้าต่างย่อไว้ ห้ามปิด)" "Green"
        Say "   ครั้งต่อไปเปิดด้วยปุ่ม 'FaceScanner เซิร์ฟเวอร์' บนหน้าจอ"
        Say "   เครื่องสแกนเครื่องอื่นให้ตอบชื่อเซิร์ฟเวอร์ว่า $env:COMPUTERNAME (IP ตอนนี้: $ips)"
        Say "   ถ้า Windows ถามเรื่องไฟร์วอลล์ ให้กดอนุญาต (Private network)"
        if (-not $env:FS_NO_BROWSER) { Start-Process "$Url/" }
    } else {
        Link "FaceScanner เปิดสแกน" (Join-Path $scn "scan.bat") $scn "shell32.dll,137"
        Link "FaceScanner ลงทะเบียนใบหน้า" (Join-Path $scn "enroll.bat") $scn "shell32.dll,269"
        Say " ติดตั้งเสร็จแล้ว บนหน้าจอ (Desktop) มีปุ่ม:" "Green"
        Say "   FaceScanner เปิดสแกน          เปิดจอสแกน (กล้องเปิดเอง กด q เพื่อปิด)"
        Say "   FaceScanner ลงทะเบียนใบหน้า   ลงทะเบียนนักเรียนด้วยกล้องเครื่องนี้"
    }
    Say "============================================================" "Green"
}

try {
    Install-FaceScanner
} catch {
    if ("$_" -notlike "FaceScanner:*") {
        Write-Host ""
        Write-Host "[x] ติดตั้งไม่สำเร็จ: $_" -ForegroundColor Red
        Write-Host "    ตรวจอินเทอร์เน็ตแล้ววางคำสั่งเดิมอีกครั้ง (ทำต่อจากที่ค้างได้)" -ForegroundColor Red
    }
}

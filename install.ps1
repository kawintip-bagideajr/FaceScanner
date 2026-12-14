# FaceScanner one-line installer
#
#   irm https://raw.githubusercontent.com/kawintip-bagideajr/FaceScanner/main/install.ps1 | iex
#
# ติดตั้งบนเครื่องเปล่าได้: ลง Python ให้เอง (เฉพาะผู้ใช้นี้ ไม่ต้องเป็นผู้ดูแลเครื่อง) ดาวน์โหลดโปรแกรม ติดตั้งส่วนประกอบ
# ดาวน์โหลดโมเดล แล้วตั้งค่าแบบถามตอบ รันซ้ำเพื่ออัปเดตได้ การตั้งค่าและข้อมูลเดิมไม่หาย
#
# ข้อความเป็นไทยเฉพาะใน Windows Terminal (Windows 11) หน้าต่าง PowerShell แบบเก่าของ Windows 10 ไม่มีฟอนต์ไทย
# ข้อความไทยจะเป็นกล่องสี่เหลี่ยม จึงใช้อังกฤษแทน บังคับได้ด้วย FS_LANG=th หรือ en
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
    $Thai = if ($env:FS_LANG) { $env:FS_LANG -like "th*" } else { [bool]($env:WT_SESSION -or $env:TERM_PROGRAM) }

    function T($th, $en) { if ($Thai) { $th } else { $en } }
    function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }
    function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
    function Fail($text) { Write-Host ""; Write-Host "[x] $text" -ForegroundColor Red; throw "FaceScanner: $text" }
    function Write-Bat($path, $body) {
        $text = "@echo off`r`nchcp 65001 >nul`r`nset PYTHONIOENCODING=utf-8`r`ncd /d `"%~dp0`"`r`n" + ($body -replace "`r?`n", "`r`n")
        [IO.File]::WriteAllText($path, $text, (New-Object Text.UTF8Encoding $false))
    }

    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host (T "  ติดตั้ง FaceScanner (ระบบเช็กชื่อด้วยใบหน้า)" "  FaceScanner installer (face check-in for schools)") -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
    Say ((T "ติดตั้งที่: " "Install folder: ") + $Root)

    # ---------------------------------------------------------------- เลือกบทบาทของเครื่อง
    $role = $env:FS_ROLE
    if (-not $role) {
        Write-Host ""
        Say (T "เครื่องนี้จะใช้ทำอะไร" "What is this computer for?") "White"
        Say (T "  1  ครบในเครื่องเดียว: เก็บข้อมูล + เว็บหลังบ้าน + สแกนหน้า (ต่อกล้องไว้)  <- กด Enter" "  1  Everything on this computer: data + admin web + face scanner (camera attached)  <- press Enter")
        Say (T "  2  เครื่องสแกนหน้าอย่างเดียว (มีเซิร์ฟเวอร์อยู่เครื่องอื่นแล้ว)" "  2  Face scanner only (the server is on another computer)")
        Say (T "  3  เซิร์ฟเวอร์อย่างเดียว (เก็บข้อมูล + เว็บหลังบ้าน ไม่มีกล้อง)" "  3  Server only (data + admin web, no camera)")
        $ans = Read-Host (T "เลือก 1, 2 หรือ 3" "Choose 1, 2 or 3")
        $role = switch ($ans) { "2" { "scanner" } "3" { "server" } default { "all" } }
    }
    if ($role -notin @("all", "scanner", "server")) { Fail "FS_ROLE must be all, scanner or server" }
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
        Say ((T "มี Python แล้ว " "Python found ") + "($(Test-Py $py $pyArgs))") "Green"
    } else {
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
        $exe = Join-Path $env:TEMP "python-$PyVersion-$arch.exe"
        Say (T "ดาวน์โหลด Python $PyVersion จาก python.org (ประมาณ 25 MB)" "Downloading Python $PyVersion from python.org (about 25 MB)")
        Invoke-WebRequest "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-$arch.exe" -OutFile $exe -UseBasicParsing
        $sig = Get-AuthenticodeSignature $exe
        if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "Python Software Foundation") {
            Remove-Item $exe -Force
            Fail (T "ไฟล์ติดตั้ง Python ไม่มีลายเซ็นของ Python Software Foundation ไม่ติดตั้ง" "The Python installer is not signed by the Python Software Foundation, not installing it")
        }
        Say (T "ติดตั้ง Python (เฉพาะผู้ใช้นี้ ใช้เวลา 1-2 นาที)" "Installing Python for this user (1-2 minutes)")
        $p = Start-Process $exe -Wait -PassThru -ArgumentList "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_test=0", "Include_doc=0", "Include_launcher=0", "Shortcuts=0"
        Remove-Item $exe -Force -ErrorAction SilentlyContinue
        if ($p.ExitCode -ne 0 -or -not (Test-Path $local)) { Fail ((T "ติดตั้ง Python ไม่สำเร็จ" "Python install failed") + " ($($p.ExitCode))") }
        $py = $local; $pyArgs = @()
        Say (T "ติดตั้ง Python แล้ว" "Python installed") "Green"
    }

    # ---------------------------------------------------------------- 2. ตัวโปรแกรม
    Step (T "2/4 ดาวน์โหลดโปรแกรม" "2/4 Downloading FaceScanner")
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
            if (-not (Test-Path (Join-Path $src $d))) { Fail "Download is missing the $d folder" }
            Copy-Item (Join-Path $src $d) $Root -Recurse -Force
        }
        Copy-Item (Join-Path $src "README.md") $Root -Force
    } finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    Say ((T "โปรแกรมอยู่ที่ " "Installed in ") + $Root) "Green"

    # ---------------------------------------------------------------- 3. ส่วนประกอบ
    Step (T "3/4 ติดตั้งส่วนประกอบ (ครั้งแรกใช้เวลาหลายนาที)" "3/4 Installing components (several minutes the first time)")
    foreach ($part in $parts) {
        $app = Join-Path $Root $part
        $vpy = Join-Path $app ".venv\Scripts\python.exe"
        Say "- $part"
        if (-not (Test-Path $vpy)) {
            & $py @pyArgs -m venv (Join-Path $app ".venv")
            if ($LASTEXITCODE -ne 0) { Fail (T "สร้าง .venv ไม่สำเร็จ" "Could not create .venv") }
        }
        & $vpy -m pip install --disable-pip-version-check -q --upgrade pip 2>$null
        & $vpy -m pip install --disable-pip-version-check -q -r (Join-Path $app "requirements.txt")
        if ($LASTEXITCODE -ne 0) { Fail (T "ติดตั้งส่วนประกอบไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้ววางคำสั่งเดิมอีกครั้ง" "Component install failed. Check the internet and paste the same command again") }
        if ($part -eq "scanner") {
            Say (T "  ดาวน์โหลดโมเดลจดจำใบหน้า (ประมาณ 40 MB)" "  Downloading face models (about 40 MB)")
            Push-Location $app
            try { & $vpy -c "from facescan.vision import MODELS, ensure_model; [ensure_model(n) for n in MODELS]" } finally { Pop-Location }
            if ($LASTEXITCODE -ne 0) { Fail (T "ดาวน์โหลดโมเดลไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้ววางคำสั่งเดิมอีกครั้ง" "Model download failed. Check the internet and paste the same command again") }
        }
    }
    Say (T "ครบแล้ว" "Done") "Green"

    # ---------------------------------------------------------------- 4. ตั้งค่า
    Step (T "4/4 ตั้งค่า" "4/4 Setup")
    $desk = if ($env:FS_DESKTOP) { $env:FS_DESKTOP } else { [Environment]::GetFolderPath("Desktop") }
    $ws = New-Object -ComObject WScript.Shell
    # ชื่อปุ่มบนหน้าจอเป็นอังกฤษ: เครื่องที่ไม่มีฟอนต์ไทยจะได้อ่านออก
    function Link($name, $target, $dir, $icon) {
        $lnk = Join-Path $desk "$name.lnk"
        $l = $ws.CreateShortcut($lnk)
        $l.TargetPath = $target; $l.WorkingDirectory = $dir
        if ($icon) { $l.IconLocation = $icon }
        $l.Save()
    }
    function Web-Link() {
        [IO.File]::WriteAllText((Join-Path $desk "FaceScanner - Admin web.url"), "[InternetShortcut]`r`nURL=$Url/`r`nIconFile=shell32.dll`r`nIconIndex=13`r`n")
    }
    # ปุ่มชื่อไทยจากรุ่นก่อน (อ่านไม่ออกในเครื่องที่ไม่มีฟอนต์ไทย)
    foreach ($old in @("FaceScanner เริ่มงาน.lnk", "FaceScanner ลงทะเบียนใบหน้า.lnk", "FaceScanner เว็บหลังบ้าน.url",
                       "FaceScanner เซิร์ฟเวอร์.lnk", "FaceScanner เปิดสแกน.lnk")) {
        Remove-Item -LiteralPath (Join-Path $desk $old) -Force -ErrorAction SilentlyContinue
    }
    $srv = Join-Path $Root "server"
    $scn = Join-Path $Root "scanner"

    if ($parts -contains "server") {
        $spy = Join-Path $srv ".venv\Scripts\python.exe"
        $crt = Join-Path $srv "data\tls\ca.crt"
        if (-not (Test-Path $crt)) {
            Push-Location $srv
            try { & $spy -m app.cli make-cert | Out-Null } finally { Pop-Location }
            if ($LASTEXITCODE -ne 0) { Fail (T "สร้างใบรับรอง https ไม่สำเร็จ" "Could not create the https certificate") }
        }
        Write-Bat (Join-Path $srv "start-server.bat") "title FaceScanner Server - do not close`n.venv\Scripts\python -m app.serve`npause`n"
        Say ""
        Say (T "ให้เบราว์เซอร์ในเครื่องนี้เชื่อใบรับรองของเซิร์ฟเวอร์ จะได้ไม่ขึ้นหน้าเตือนว่าไม่ปลอดภัย" "Let this computer's browser trust the server certificate (no 'not secure' warning)") "White"
        Say (T "Windows จะถามยืนยันอีกครั้ง ให้กด Yes (ใบรับรองนี้สร้างในเครื่องนี้เอง ใช้กับเซิร์ฟเวอร์นี้เท่านั้น)" "Windows will ask to confirm: click Yes (the certificate was made on this computer, only for this server)")
        if (-not $env:FS_NO_BROWSER -and (Read-Host (T "ติดตั้งใบรับรองไหม (Y/n)" "Install the certificate? (Y/n)")) -notmatch "^[nN]") {
            try { Import-Certificate -FilePath $crt -CertStoreLocation Cert:\CurrentUser\Root | Out-Null; Say (T "ติดตั้งใบรับรองแล้ว" "Certificate installed") "Green" }
            catch { Say (T "ข้ามการติดตั้งใบรับรอง (เปิดเว็บแล้วจะขึ้นหน้าเตือน)" "Certificate skipped (the browser will show a warning)") "Yellow" }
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
            if (-not $up) { Fail (T "เปิดเซิร์ฟเวอร์ไม่ขึ้น ดูข้อความในหน้าต่าง FaceScanner Server" "The server did not start. Look at the 'FaceScanner Server' window") }
        }
        Say (T "เซิร์ฟเวอร์เปิดอยู่" "Server is running") "Green"
    }

    if ($parts -contains "scanner") {
        $vpy = Join-Path $scn ".venv\Scripts\python.exe"
        Push-Location $scn
        try {
            if ($role -eq "all") { & $vpy setup_scanner.py --local-server $srv } else { & $vpy setup_scanner.py }
        } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { Fail (T "ยังตั้งค่าไม่เสร็จ วางคำสั่งเดิมอีกครั้งเพื่อทำต่อ" "Setup not finished. Paste the same command again to continue") }
    }

    Say ""
    Say "============================================================" "Green"
    if ($role -eq "all") {
        Write-Bat (Join-Path $Root "start.bat") @"
title FaceScanner
curl -sk --max-time 2 $Url/health >nul 2>&1 && goto up
echo Starting the server...
start "FaceScanner Server" /min "%~dp0server\start-server.bat"
for /l %%i in (1,1,40) do (
  ping -n 2 127.0.0.1 >nul
  curl -sk --max-time 2 $Url/health >nul 2>&1 && goto up
)
echo [!] The server is not answering yet. The scanner still works and sends the records later.
:up
cd /d "%~dp0scanner"
.venv\Scripts\python run_scanner.py
if errorlevel 1 pause
"@
        Link "FaceScanner - Start" (Join-Path $Root "start.bat") $Root "shell32.dll,137"
        Link "FaceScanner - Enroll faces" (Join-Path $scn "enroll.bat") $scn "shell32.dll,269"
        Web-Link
        Say (T " ติดตั้งเสร็จแล้ว บนหน้าจอ (Desktop) มีปุ่ม:" " Installed. On the desktop:") "Green"
        Say (T "   FaceScanner - Start          กดทุกเช้า: เปิดเซิร์ฟเวอร์และจอสแกนในครั้งเดียว" "   FaceScanner - Start          every morning: starts the server and the scanner")
        Say (T "   FaceScanner - Admin web      เช็กชื่อ นักเรียน ใบลา รายงาน ตั้งค่า" "   FaceScanner - Admin web      attendance, students, leave, reports, settings")
        Say (T "   FaceScanner - Enroll faces   ลงทะเบียนใบหน้านักเรียนด้วยกล้องเครื่องนี้" "   FaceScanner - Enroll faces   enroll student faces with this camera")
        Say ""
        Say (T " ขั้นต่อไป: เว็บหลังบ้าน (กำลังเปิดให้) ตั้งบัญชีผู้ดูแล > เพิ่มนักเรียน > ลงทะเบียนใบหน้า" " Next: in the admin web (opening now) create the admin account > add students > enroll faces")
        Say (T " จอสแกนจะยังจำใครไม่ได้ จนกว่าจะลงทะเบียนใบหน้า" " The scanner will not recognise anyone until faces are enrolled") "Yellow"
        if (-not $env:FS_NO_BROWSER) { Start-Process "$Url/" }
    } elseif ($role -eq "server") {
        Link "FaceScanner - Server" (Join-Path $srv "start-server.bat") $srv "shell32.dll,15"
        Web-Link
        Say (T " ติดตั้งเสร็จแล้ว เซิร์ฟเวอร์เปิดอยู่ (หน้าต่างย่อไว้ ห้ามปิด)" " Installed. The server is running (minimised window, do not close it)") "Green"
        Say (T "   ครั้งต่อไปเปิดด้วยปุ่ม 'FaceScanner - Server' บนหน้าจอ" "   Next time start it with 'FaceScanner - Server' on the desktop")
        Say ((T "   เครื่องสแกนเครื่องอื่นให้ตอบชื่อเซิร์ฟเวอร์ว่า " "   Other scanners: server name is ") + $env:COMPUTERNAME)
        Say (T "   ถ้า Windows ถามเรื่องไฟร์วอลล์ ให้กดอนุญาต (Private network)" "   If Windows asks about the firewall, click Allow (Private network)")
        if (-not $env:FS_NO_BROWSER) { Start-Process "$Url/" }
    } else {
        Link "FaceScanner - Scan" (Join-Path $scn "scan.bat") $scn "shell32.dll,137"
        Link "FaceScanner - Enroll faces" (Join-Path $scn "enroll.bat") $scn "shell32.dll,269"
        Say (T " ติดตั้งเสร็จแล้ว บนหน้าจอ (Desktop) มีปุ่ม:" " Installed. On the desktop:") "Green"
        Say (T "   FaceScanner - Scan           เปิดจอสแกน (กล้องเปิดเอง กด q เพื่อปิด)" "   FaceScanner - Scan           opens the scanner (q to close)")
        Say (T "   FaceScanner - Enroll faces   ลงทะเบียนใบหน้านักเรียนด้วยกล้องเครื่องนี้" "   FaceScanner - Enroll faces   enroll student faces with this camera")
    }
    Say "============================================================" "Green"
}

try {
    Install-FaceScanner
} catch {
    if ("$_" -notlike "FaceScanner:*") {
        Write-Host ""
        Write-Host "[x] Install failed: $_" -ForegroundColor Red
        Write-Host "    Check the internet and paste the same command again (it continues where it stopped)" -ForegroundColor Red
    }
}

# FaceScanner one-line installer
#
#   irm https://raw.githubusercontent.com/kawintip-bagideajr/FaceScanner/main/install.ps1 | iex
#
# ติดตั้งบนเครื่องเปล่าได้: ลง Python ให้เอง (เฉพาะผู้ใช้นี้ ไม่ต้องเป็นผู้ดูแลเครื่อง) ดาวน์โหลดโปรแกรม ติดตั้งส่วนประกอบ
# ดาวน์โหลดโมเดล แล้วตั้งค่าแบบถามตอบ รันซ้ำเพื่ออัปเดตได้ การตั้งค่าและข้อมูลเดิมไม่หาย
#
# ปรับได้ด้วยตัวแปรแวดล้อม: FS_HOME (ที่ติดตั้ง), FS_ROLE (scanner|server), FS_SRC_ZIP (ใช้ zip ในเครื่องแทน GitHub)

function Install-FaceScanner {
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"   # แถบความคืบหน้าของ PowerShell 5 ทำให้ดาวน์โหลดช้ามาก
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
    $env:PYTHONIOENCODING = "utf-8"

    $Repo = "kawintip-bagideajr/FaceScanner"
    $Branch = "main"
    $PyVersion = "3.11.9"
    $Home_ = if ($env:FS_HOME) { $env:FS_HOME } else { Join-Path $env:USERPROFILE "FaceScanner" }

    function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }
    function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
    function Fail($text) { Write-Host ""; Write-Host "[x] $text" -ForegroundColor Red; throw "FaceScanner: $text" }

    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  ติดตั้ง FaceScanner (ระบบเช็กชื่อด้วยใบหน้า)" -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
    Say "ติดตั้งที่: $Home_"

    # ---------------------------------------------------------------- เลือกบทบาทของเครื่อง
    $role = $env:FS_ROLE
    if (-not $role) {
        Write-Host ""
        Say "เครื่องนี้จะใช้ทำอะไร" "White"
        Say "  1  เครื่องสแกนหน้า (ต่อกล้อง ตั้งที่ประตู)  <- กด Enter"
        Say "  2  เครื่องเซิร์ฟเวอร์ (เก็บข้อมูล เปิดเว็บหลังบ้าน มีได้เครื่องเดียวในโรงเรียน)"
        $ans = Read-Host "เลือก 1 หรือ 2"
        $role = if ($ans -eq "2") { "server" } else { "scanner" }
    }
    if ($role -notin @("scanner", "server")) { Fail "FS_ROLE ต้องเป็น scanner หรือ server" }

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
        $url = "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-$arch.exe"
        $exe = Join-Path $env:TEMP "python-$PyVersion-$arch.exe"
        Say "ดาวน์โหลด Python $PyVersion จาก python.org (ประมาณ 25 MB)"
        Invoke-WebRequest $url -OutFile $exe -UseBasicParsing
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
        $src = Get-ChildItem (Join-Path $tmp "x") -Directory | Select-Object -First 1
        if (-not (Test-Path (Join-Path $src.FullName $role))) { Fail "ไฟล์ที่ดาวน์โหลดไม่มีโฟลเดอร์ $role" }
        New-Item -ItemType Directory -Force $Home_ | Out-Null
        # คัดลอกทับเฉพาะไฟล์โปรแกรม config.json, data, .venv ของเดิมไม่ถูกแตะ (ไม่มีใน zip)
        foreach ($d in @($role, "tools")) {
            Copy-Item (Join-Path $src.FullName $d) $Home_ -Recurse -Force
        }
        Copy-Item (Join-Path $src.FullName "README.md") $Home_ -Force
    } finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    $app = Join-Path $Home_ $role
    Say "โปรแกรมอยู่ที่ $app" "Green"

    # ---------------------------------------------------------------- 3. ส่วนประกอบ
    Step "3/4 ติดตั้งส่วนประกอบ (ครั้งแรกใช้เวลาหลายนาที)"
    Push-Location $app
    try {
        $vpy = Join-Path $app ".venv\Scripts\python.exe"
        if (-not (Test-Path $vpy)) {
            & $py @pyArgs -m venv .venv
            if ($LASTEXITCODE -ne 0) { Fail "สร้าง .venv ไม่สำเร็จ" }
        }
        & $vpy -m pip install --disable-pip-version-check -q --upgrade pip 2>$null
        & $vpy -m pip install --disable-pip-version-check -q -r requirements.txt
        if ($LASTEXITCODE -ne 0) { Fail "ติดตั้งส่วนประกอบไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้วรันคำสั่งเดิมอีกครั้ง" }
        if ($role -eq "scanner") {
            Say "ดาวน์โหลดโมเดลจดจำใบหน้า (ประมาณ 40 MB)"
            & $vpy -c "from facescan.vision import MODELS, ensure_model; [ensure_model(n) for n in MODELS]"
            if ($LASTEXITCODE -ne 0) { Fail "ดาวน์โหลดโมเดลไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้วรันคำสั่งเดิมอีกครั้ง" }
        }
        Say "ครบแล้ว" "Green"

        # ------------------------------------------------------------ 4. ตั้งค่า
        Step "4/4 ตั้งค่า"
        $desk = [Environment]::GetFolderPath("Desktop")
        $ws = New-Object -ComObject WScript.Shell
        function Link($name, $target, $icon) {
            $l = $ws.CreateShortcut((Join-Path $desk "$name.lnk"))
            $l.TargetPath = $target; $l.WorkingDirectory = $app
            if ($icon) { $l.IconLocation = $icon }
            $l.Save()
        }
        if ($role -eq "scanner") {
            & $vpy setup_scanner.py
            if ($LASTEXITCODE -ne 0) { Fail "ยังตั้งค่าไม่เสร็จ รันคำสั่งเดิมอีกครั้งเพื่อทำต่อ" }
            Link "FaceScanner เปิดสแกน" (Join-Path $app "เปิดสแกน.bat") "shell32.dll,117"
            Link "FaceScanner ลงทะเบียนใบหน้า" (Join-Path $app "ลงทะเบียนใบหน้า.bat") "shell32.dll,269"
            Say ""
            Say "เสร็จแล้ว บนหน้าจอ (Desktop) มีปุ่ม:" "Green"
            Say "  FaceScanner ลงทะเบียนใบหน้า   ลงทะเบียนนักเรียนด้วยกล้องเครื่องนี้"
            Say "  FaceScanner เปิดสแกน          เปิดจอสแกน (กล้องเปิดเอง กด q เพื่อปิด)"
            if ((Read-Host "เปิดจอสแกนเลยไหม (y/N)") -match "^[yY]") { Start-Process (Join-Path $app "เปิดสแกน.bat") -WorkingDirectory $app }
        } else {
            $crt = Join-Path $app "data\tls\ca.crt"
            if (-not (Test-Path $crt)) {
                & $vpy -m app.cli make-cert
                if ($LASTEXITCODE -ne 0) { Fail "สร้างใบรับรอง https ไม่สำเร็จ" }
            }
            $bat = Join-Path $app "เปิดเซิร์ฟเวอร์.bat"
            $text = "@echo off`r`nchcp 65001 >nul`r`nset PYTHONIOENCODING=utf-8`r`ntitle FaceScanner Server (ห้ามปิดหน้าต่างนี้)`r`ncd /d `"%~dp0`"`r`n.venv\Scripts\python -m app.serve`r`npause`r`n"
            [IO.File]::WriteAllText($bat, $text, (New-Object Text.UTF8Encoding $false))
            Link "FaceScanner เซิร์ฟเวอร์" $bat "shell32.dll,15"
            Say ""
            Say "ให้เบราว์เซอร์ในเครื่องนี้เชื่อใบรับรองของโรงเรียน จะได้ไม่ขึ้นหน้าเตือนว่าไม่ปลอดภัย" "White"
            Say "Windows จะถามยืนยันอีกครั้ง ให้กด Yes (ใบรับรองนี้สร้างในเครื่องนี้เอง ใช้กับเซิร์ฟเวอร์นี้เท่านั้น)"
            if ((Read-Host "ติดตั้งใบรับรองไหม (Y/n)") -notmatch "^[nN]") {
                try { Import-Certificate -FilePath $crt -CertStoreLocation Cert:\CurrentUser\Root | Out-Null; Say "ติดตั้งใบรับรองแล้ว" "Green" }
                catch { Say "ข้ามการติดตั้งใบรับรอง (เปิดเว็บแล้วจะขึ้นหน้าเตือน)" "Yellow" }
            }
            Start-Process $bat -WorkingDirectory $app
            Start-Sleep -Seconds 4
            Start-Process "https://localhost:8000"
            $ips = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notmatch "^(127|169\.254)\." }).IPAddress -join ", "
            Say ""
            Say "เสร็จแล้ว เซิร์ฟเวอร์เปิดอยู่ในหน้าต่างใหม่ (ห้ามปิด) และเปิดเว็บให้แล้ว" "Green"
            Say "  ครั้งแรกเว็บจะให้ตั้งบัญชีผู้ดูแลระบบ"
            Say "  ครั้งต่อไปเปิดด้วยปุ่ม 'FaceScanner เซิร์ฟเวอร์' บนหน้าจอ"
            Say "  เครื่องสแกนเครื่องอื่นให้ตอบชื่อเซิร์ฟเวอร์ว่า $env:COMPUTERNAME (IP ตอนนี้: $ips)"
            Say "  ถ้า Windows ถามเรื่องไฟร์วอลล์ ให้กดอนุญาต (Private network)"
        }
    } finally {
        Pop-Location
    }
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

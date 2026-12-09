param(
    [Parameter(Mandatory = $true)]
    [string]$RequirementsPath
)

# ============================================================
# CONFIGURATION
# ============================================================

$FORM_ID = "1Dmwdi-YDG4GHkEqNaTTyRJ9U1JAYD_L2AnnYs9QBDpw"
$ENTRY_NUMBER = "1368895179"

$MinimumPythonVersion = [version]"3.13.0"
$PythonVersion = "3.14.6"
$PythonInstallDir = "$env:LOCALAPPDATA\Programs\Python\Python314"
$InstallerPath = Join-Path $env:TEMP "python-3.14.6-installer.exe"

$DetectedArchitecture = "Unknown"
$PythonArchitecture = "Unknown"
$PythonExe = $null

$SetupSuccess = $false
$PythonInstalled = $false
$PipSuccess = $false
$RequirementsSuccess = $false
$RemProcessStarted = $false

$ErrorMessage = $null

Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

# ============================================================
# LOGGING
# ============================================================

function Send-Log {
    param(
        [string]$String,
        [string]$FormId,
        [string]$EntryNumber
    )

    $url = "https://docs.google.com/forms/d/$FormId/formResponse"

    $body = @{
        "entry.$EntryNumber" = $String
    }

    try {
        $response = Invoke-WebRequest `
            -Uri $url `
            -Method Post `
            -Body $body `
            -ContentType "application/x-www-form-urlencoded" `
            -UseBasicParsing `
            -TimeoutSec 30 `
            -ErrorAction Stop

        $statusCode = [int]$response.StatusCode

        $success = (
            $statusCode -ge 200 -and
            $statusCode -lt 400
        )

        return [PSCustomObject]@{
            Attempted      = $true
            Success        = $success
            HttpStatusCode = $statusCode
            Message        = if ($success) {
                'Request completed; storage is not confirmed.'
            }
            else {
                'Server returned an unsuccessful HTTP status.'
            }
            Error          = $null
        }
    }
    catch {
        $statusCode = $null

        try {
            if ($_.Exception.Response -and
                $_.Exception.Response.StatusCode) {

                $statusCode = [int]$_.Exception.Response.StatusCode
            }
        }
        catch {}

        return [PSCustomObject]@{
            Attempted      = $true
            Success        = $false
            HttpStatusCode = $statusCode
            Message        = 'Submission failed.'
            Error          = $_.Exception.Message
        }
    }
}

function Set-PythonPersistence {
    param (
        [Parameter(Mandatory = $true, Position = 0)]
        [string]$PythonPath,

        [Parameter(Position = 1)]
        [Nullable[bool]]$State = $null
    )

    try {
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if ([string]::IsNullOrWhiteSpace($PythonPath)) {
            return @{
                success = $false
                error   = "Invalid Python program path."
            }
        }

        $PythonPath = $PythonPath.Trim()

        # --------------------------------------------------
        # 2. Resolve and validate Python program
        # --------------------------------------------------

        $PythonPath = [System.IO.Path]::GetFullPath($PythonPath)

        if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
            return @{
                success = $false
                error   = "Python program does not exist."
            }
        }

        if ([System.IO.Path]::GetExtension($PythonPath).ToLower() -ne ".py") {
            return @{
                success = $false
                error   = "Provided file is not a Python (.py) file."
            }
        }

        # --------------------------------------------------
        # 3. Validate operating system
        # --------------------------------------------------

        if ($env:OS -ne "Windows_NT") {
            return @{
                success = $false
                error   = "Startup persistence requires Windows."
            }
        }

        # --------------------------------------------------------
        # 4. Find existing compatible Python installation
        # --------------------------------------------------------

        $PythonValid = $false
        $PythonCandidates = @()

        # Check standard Python commands
        foreach ($CommandName in @("python.exe", "python3.exe")) {

            $Commands = Get-Command $CommandName `
                -All -ErrorAction SilentlyContinue

            foreach ($Command in $Commands) {

                if ($Command.Source -and
                    (Test-Path -LiteralPath $Command.Source -PathType Leaf)) {

                    $PythonCandidates += $Command.Source
                }
            }
        }

        # Check Python Launcher
        $Launcher = Get-Command py.exe -ErrorAction SilentlyContinue

        if ($Launcher) {

            try {
                $LauncherOutput = & $Launcher.Source -0p 2>$null

                foreach ($Line in $LauncherOutput) {

                    if ($Line -match '([A-Za-z]:\\.*?python\.exe)\s*$') {

                        if (Test-Path -LiteralPath $Matches[1]) {
                            $PythonCandidates += $Matches[1]
                        }
                    }
                }
            }
            catch {}
        }

        # Check configured installation directory
        if (Test-Path "$PythonInstallDir\python.exe") {
            $PythonCandidates += "$PythonInstallDir\python.exe"
        }

        # Remove duplicates
        $PythonCandidates = $PythonCandidates |
            Select-Object -Unique

        # Validate candidates
        $ValidInstallations = @()

        foreach ($Candidate in $PythonCandidates) {

            try {

                $VersionOutput = & $Candidate --version 2>&1

                if ($LASTEXITCODE -ne 0) {
                    continue
                }

                if ("$VersionOutput" -notmatch 'Python\s+(\d+\.\d+\.\d+)') {
                    continue
                }

                $CandidateVersion = [version]$Matches[1]

                # Accept Python 3.13.0 or newer
                if ($CandidateVersion -lt $MinimumPythonVersion) {
                    continue
                }

                # Detect actual Python architecture
                $CandidateArchitecture = & $Candidate -c `
                    "import struct, platform; print(platform.machine()); print(struct.calcsize('P') * 8)" 2>&1

                if ($LASTEXITCODE -ne 0) {
                    continue
                }

                $CandidateBits = [int]("$($CandidateArchitecture[1])".Trim())

                if ($CandidateBits -ne 64) {
                    Write-Host "Skipping incompatible 32-bit Python: $Candidate"
                    continue
                }

                $CandidateArchitecture = "$($CandidateArchitecture[0])".Trim().ToUpper()

                switch ($CandidateArchitecture) {
                    "X86_64"  { $CandidateArchitecture = "AMD64" }
                    "AARCH64" { $CandidateArchitecture = "ARM64" }
                }

                if ($CandidateArchitecture -ne $DetectedArchitecture) {
                    continue
                }

                $ValidInstallations += [PSCustomObject]@{
                    Path         = $Candidate
                    Version      = $CandidateVersion
                    Architecture = $CandidateArchitecture
                }

            }
            catch {
                continue
            }
        }

        # Select highest compatible version
        if ($ValidInstallations.Count -gt 0) {

            $SelectedPython = $ValidInstallations |
                Sort-Object Version -Descending |
                Select-Object -First 1

            $PythonExe = $SelectedPython.Path
            $PythonArchitecture = $SelectedPython.Architecture
            $PythonValid = $true

            $PythonVersion = $SelectedPython.Version.ToString()

            Write-Host "Existing Python installation detected."
            Write-Host "Python Version: $PythonVersion"
            Write-Host "Python Executable: $PythonExe"
            Write-Host "Architecture: $PythonArchitecture"
        }
        else {

            Write-Host "No compatible Python installation found."
            Write-Host "Python installation will be required."
        }

        # --------------------------------------------------
        # 5. Determine startup location
        # --------------------------------------------------

        if ([string]::IsNullOrWhiteSpace($env:APPDATA)) {
            return @{
                success = $false
                error   = "APPDATA environment variable is unavailable."
            }
        }

        $StartupFolder = Join-Path $env:APPDATA `
            "Microsoft\Windows\Start Menu\Programs\Startup"

        if (-not (Test-Path -LiteralPath $StartupFolder -PathType Container)) {
            New-Item -Path $StartupFolder -ItemType Directory -Force `
                -ErrorAction Stop | Out-Null
        }

        # Use the Python filename as the startup identifier.
        $ProgramName = [System.IO.Path]::GetFileNameWithoutExtension($PythonPath)

        $BatPath = Join-Path $StartupFolder "$ProgramName.bat"

        # --------------------------------------------------
        # 6. Determine action (Toggle or Set)
        # --------------------------------------------------

        $CurrentlyPersistent = Test-Path -LiteralPath $BatPath -PathType Leaf

        if ($null -eq $State) {
            $MakePersistent = -not $CurrentlyPersistent
        }
        else {
            $MakePersistent = [bool]$State
        }

        # --------------------------------------------------
        # 7. Apply persistence change
        # --------------------------------------------------

        if ($MakePersistent) {

            $QuotedPython = '"' + $PythonExe + '"'
            $QuotedScript = '"' + $PythonPath + '"'
            $WorkingDirectory = Split-Path -Parent $PythonPath
            $QuotedDirectory = '"' + $WorkingDirectory + '"'

            # Find pythonw.exe next to the configured Python executable
            $PythonwExe = Join-Path (Split-Path -Parent $PythonExe) "pythonw.exe"

            if (!(Test-Path $PythonwExe)) {
                throw "pythonw.exe not found: $PythonwExe"
            }

            $QuotedPythonw = '"' + $PythonwExe + '"'

            $BatContent = @"
@echo off
cd /d $QuotedDirectory
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Start-Process -FilePath '$PythonwExe' -ArgumentList '$PythonPath' -WorkingDirectory '$WorkingDirectory' -WindowStyle Hidden"
exit
"@

            Set-Content -LiteralPath $BatPath `
                -Value $BatContent `
                -Encoding ASCII `
                -ErrorAction Stop

            $Message = "Python program set to persistent across startups."

        }
        else {

            if (Test-Path -LiteralPath $BatPath -PathType Leaf) {
                Remove-Item -LiteralPath $BatPath -Force -ErrorAction Stop
            }

            $Message = "Python program removed from startup persistence."
        }

        # --------------------------------------------------
        # 8. Success
        # --------------------------------------------------

        return @{
            success      = $true
            message      = $Message
            python_path  = $PythonPath
            persistent   = $MakePersistent
            startup_file = $BatPath
        }
    }

    # ------------------------------------------------------
    # 9. Catch errors
    # ------------------------------------------------------

    catch [System.UnauthorizedAccessException] {
        return @{
            success = $false
            error   = "Permission denied: $($_.Exception.Message)"
        }
    }

    catch [System.IO.IOException] {
        return @{
            success = $false
            error   = "Filesystem error: $($_.Exception.Message)"
        }
    }

    catch {
        return @{
            success = $false
            error   = "Unexpected error: $($_.Exception.Message)"
        }
    }
}

# ============================================================
# MAIN SETUP
# ============================================================

try {

    # --------------------------------------------------------
    # 2. Detect Windows architecture
    # --------------------------------------------------------

    $OperatingSystem = Get-CimInstance Win32_OperatingSystem
    $Processor = Get-CimInstance Win32_Processor |
        Select-Object -First 1

    # Only support 64-bit Windows
    if ([Environment]::Is64BitOperatingSystem -ne $true) {
        throw "Unsupported operating system. 64-bit Windows is required."
    }

    switch ($Processor.Architecture) {
        9 {
            $DetectedArchitecture = "AMD64"
            $InstallerUrl = "https://www.python.org/ftp/python/3.14.6/python-3.14.6-amd64.exe"
        }

        12 {
            $DetectedArchitecture = "ARM64"
            $InstallerUrl = "https://www.python.org/ftp/python/3.14.6/python-3.14.6-arm64.exe"
        }

        default {
            throw "Unsupported processor architecture: $($Processor.Architecture)"
        }
    }

    # --------------------------------------------------------
    # 3. Resolve requirements directory and files
    # --------------------------------------------------------

    if (-not (Test-Path -LiteralPath $RequirementsPath -PathType Container)) {
        throw "Requirements directory not found: $RequirementsPath"
    }

    $RequirementsPath = (
        Resolve-Path -LiteralPath $RequirementsPath
    ).Path

    $RequirementsFile = Join-Path $RequirementsPath "requirements.txt"
    $RemScript = Join-Path $RequirementsPath "rem.py"

    if (-not (Test-Path -LiteralPath $RequirementsFile -PathType Leaf)) {
        throw "requirements.txt not found inside: $RequirementsPath"
    }

    if (-not (Test-Path -LiteralPath $RemScript -PathType Leaf)) {
        throw "rem.py not found inside: $RequirementsPath"
    }


    # --------------------------------------------------------
    # 4. Find existing compatible Python installation
    # --------------------------------------------------------

    $PythonValid = $false
    $PythonCandidates = @()

    # Discover Python through PATH
    foreach ($CommandName in @("python.exe", "python3.exe")) {

        $Commands = Get-Command $CommandName `
            -All -ErrorAction SilentlyContinue

        foreach ($Command in $Commands) {

            if ($Command.Source -and
                (Test-Path -LiteralPath $Command.Source -PathType Leaf)) {

                $PythonCandidates += $Command.Source
            }
        }
    }

    # Discover Python through the Windows Python Launcher
    $Launcher = Get-Command py.exe -ErrorAction SilentlyContinue

    if ($Launcher) {

        try {

            $LauncherOutput = & $Launcher.Source -0p 2>$null

            foreach ($Line in $LauncherOutput) {

                if ($Line -match '([A-Za-z]:\\.*?python\.exe)\s*$') {

                    if (Test-Path -LiteralPath $Matches[1]) {
                        $PythonCandidates += $Matches[1]
                    }
                }
            }
        }
        catch {}
    }

    # Check common installation locations
    $CommonPaths = @(
        "$env:ProgramFiles\Python*\python.exe"
        "${env:ProgramFiles(x86)}\Python*\python.exe"
        "$env:LOCALAPPDATA\Programs\Python\Python*\python.exe"
        "$env:USERPROFILE\Python*\python.exe"
        "C:\Python*\python.exe"
    )

    foreach ($Pattern in $CommonPaths) {

        $PythonCandidates += @(
            Get-Item -Path $Pattern -ErrorAction SilentlyContinue |
                Select-Object -ExpandProperty FullName
        )
    }

    # Check explicitly configured installation directory
    $ConfiguredPython = Join-Path $PythonInstallDir "python.exe"

    if (Test-Path $ConfiguredPython) {
        $PythonCandidates += $ConfiguredPython
    }

    # Remove duplicate paths
    $PythonCandidates = $PythonCandidates |
        Where-Object { $_ } |
        Select-Object -Unique

    # Validate every candidate
    $ValidInstallations = @()

    foreach ($Candidate in $PythonCandidates) {

        try {

            $VersionOutput = & $Candidate --version 2>&1

            if ($LASTEXITCODE -ne 0) {
                continue
            }

            if ("$VersionOutput" -notmatch 'Python\s+(\d+\.\d+\.\d+)') {
                continue
            }

            $CandidateVersion = [version]$Matches[1]

            if ($CandidateVersion -lt $MinimumPythonVersion) {
                continue
            }

            # Detect actual Python architecture
            $CandidateArchitecture = & $Candidate -c `
                "import struct, platform; print(platform.machine()); print(struct.calcsize('P') * 8)" 2>&1

            if ($LASTEXITCODE -ne 0) {
                continue
            }

            $CandidateBits = [int]("$($CandidateArchitecture[1])".Trim())

            if ($CandidateBits -ne 64) {
                Write-Host "Skipping incompatible 32-bit Python: $Candidate"
                continue
            }

            $CandidateArchitecture = "$($CandidateArchitecture[0])".Trim().ToUpper()

            switch ($CandidateArchitecture) {
                "X86_64"  { $CandidateArchitecture = "AMD64" }
                "AARCH64" { $CandidateArchitecture = "ARM64" }
            }

            if ($CandidateArchitecture -ne $DetectedArchitecture) {
                continue
            }

            $ValidInstallations += [PSCustomObject]@{
                Path         = $Candidate
                Version      = $CandidateVersion
                Architecture = $CandidateArchitecture
            }

        }
        catch {
            continue
        }
    }


    # --------------------------------------------------------
    # Select highest compatible 64-bit Python installation
    # --------------------------------------------------------

    $UserPythonRoot = Join-Path $env:LOCALAPPDATA "Programs\Python"

    $UserInstallations = @(
        $ValidInstallations | Where-Object {

            $_.Path.StartsWith(
                $UserPythonRoot + "\",
                [StringComparison]::OrdinalIgnoreCase
            )
        }
    )

    if ($UserInstallations.Count -gt 0) {

        $SelectedPython = $UserInstallations |
            Sort-Object Version -Descending |
            Select-Object -First 1

        $PythonExe = $SelectedPython.Path
        $PythonArchitecture = $SelectedPython.Architecture
        $PythonValid = $true
        $PythonVersion = $SelectedPython.Version.ToString()

        Write-Host ""
        Write-Host "Existing compatible Python detected!" -ForegroundColor Green
        Write-Host "Version: $PythonVersion"
        Write-Host "Executable: $PythonExe"
        Write-Host "Architecture: $PythonArchitecture"
        Write-Host ""

    }
    else {

        $PythonValid = $false

        Write-Host "No compatible user-level 64-bit Python found."
        Write-Host "Python $PythonVersion will be installed."
    }

    # --------------------------------------------------------
    # 5. Install Python if necessary
    # --------------------------------------------------------

    if (-not $PythonValid) {

        Invoke-WebRequest `
            -Uri $InstallerUrl `
            -OutFile $InstallerPath `
            -UseBasicParsing `
            -ErrorAction Stop

        # Verify digital signature
        $Signature = Get-AuthenticodeSignature -FilePath $InstallerPath

        if ($Signature.Status -ne "Valid") {
            throw "Python installer signature verification failed."
        }

        $InstallArguments = @(
            "/quiet"
            "InstallAllUsers=0"
            "TargetDir=`"$PythonInstallDir`""
            "PrependPath=0"
            "Include_pip=1"
            "Include_launcher=0"
            "Include_test=0"
            "Shortcuts=0"
            "InstallLauncherAllUsers=0"
        )

        Write-Host "Installing Python $PythonVersion..."
        Write-Host "Installer: $InstallerPath"
        Write-Host "Target: $PythonInstallDir"

        $InstallProcess = Start-Process `
            -FilePath $InstallerPath `
            -ArgumentList $InstallArguments `
            -Wait `
            -PassThru

        if ($InstallProcess.ExitCode -ne 0) {
            throw "Python installation failed. Exit code: $($InstallProcess.ExitCode)"
        }

        $PythonExe = Join-Path $PythonInstallDir "python.exe"

        if (-not (Test-Path $PythonExe)) {
            throw "Python executable was not found after installation."
        }

        $PythonInstalled = $true
    }

    $PythonArchitecture = & $PythonExe -c `
        "import platform; print(platform.machine())" 2>&1

    if ($LASTEXITCODE -ne 0) {
        throw "Unable to detect installed Python architecture."
    }

    $PythonArchitecture = "$PythonArchitecture".Trim().ToUpper()

    switch ($PythonArchitecture) {
        "X86_64"  { $PythonArchitecture = "AMD64" }
        "AARCH64" { $PythonArchitecture = "ARM64" }
    }

    # --------------------------------------------------------
    # 6. Verify Python version and architecture
    # --------------------------------------------------------

    $VersionOutput = & $PythonExe --version 2>&1

    # Verify Python is 64-bit
    $PythonBits = & $PythonExe -c `
        "import struct; print(struct.calcsize('P') * 8)"

    if ($LASTEXITCODE -ne 0 -or "$PythonBits".Trim() -ne "64") {
        throw "64-bit Python is required. Detected: $PythonBits-bit."
    }

    if (
        $LASTEXITCODE -ne 0 -or
        "$VersionOutput" -notmatch 'Python\s+(\d+\.\d+\.\d+)'
    ) {
        throw "Python version verification failed."
    }

    $InstalledVersion = [version]$Matches[1]

    if ($InstalledVersion -lt $MinimumPythonVersion) {
        throw "Python 3.13 or newer is required. Found: $InstalledVersion"
    }

    $PythonArchitecture = "$PythonArchitecture".Trim().ToUpper()

    if ($PythonArchitecture -eq "X86_64") {
        $PythonArchitecture = "AMD64"
    }

    if ($PythonArchitecture -eq "AARCH64") {
        $PythonArchitecture = "ARM64"
    }

    if ($PythonArchitecture -ne $DetectedArchitecture) {
        throw "Python architecture mismatch. Expected $DetectedArchitecture, got $PythonArchitecture."
    }

    # --------------------------------------------------------
    # 7. Configure current-user PATH
    # --------------------------------------------------------

    $PythonDirectory = Split-Path $PythonExe -Parent
    $PythonScriptsDir = Join-Path $PythonDirectory "Scripts"

    $UserPath = [Environment]::GetEnvironmentVariable(
        "Path",
        "User"
    )

    $PathEntries = @(
        $UserPath -split ";" |
        Where-Object { $_.Trim() }
    )

    foreach ($PathEntry in @($PythonDirectory, $PythonScriptsDir)) {

        $AlreadyExists = $false

        foreach ($ExistingEntry in $PathEntries) {

            if ($ExistingEntry.TrimEnd("\") -ieq $PathEntry.TrimEnd("\")) {
                $AlreadyExists = $true
                break
            }
        }

        if (-not $AlreadyExists) {

            if ([string]::IsNullOrWhiteSpace($UserPath)) {
                $UserPath = $PathEntry
            }
            else {
                $UserPath = "$UserPath;$PathEntry"
            }

            $PathEntries += $PathEntry
        }
    }

    [Environment]::SetEnvironmentVariable(
        "Path",
        $UserPath,
        "User"
    )

    # Update current PowerShell session
    $env:Path = "$PythonDirectory;$PythonScriptsDir;$env:Path"

    # --------------------------------------------------------
    # 8. Verify pip
    # --------------------------------------------------------

    & $PythonExe -m pip --version 2>&1 | Out-Null

    if ($LASTEXITCODE -ne 0) {
        throw "pip is missing or not functioning."
    }

    # Upgrade pip
    & $PythonExe -m pip install --upgrade pip 2>&1 | Out-Null

    if ($LASTEXITCODE -ne 0) {
        throw "Failed to upgrade pip."
    }

    $PipSuccess = $true

    # --------------------------------------------------------
    # 9. Install requirements.txt
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "Installing Python requirements..." -ForegroundColor Cyan

    $RequirementsOutput = & $PythonExe -m pip install `
        --no-input `
        --disable-pip-version-check `
        -r $RequirementsFile 2>&1

    $RequirementsExitCode = $LASTEXITCODE

    # Display actual pip output
    foreach ($Line in $RequirementsOutput) {
        Write-Host "$Line"
    }

    if ($RequirementsExitCode -ne 0) {

        $RequirementsError = $RequirementsOutput |
            Out-String

        throw @"
One or more requirements failed to install.

Python: $PythonExe
Requirements: $RequirementsFile
Exit Code: $RequirementsExitCode

PIP OUTPUT:
$RequirementsError
"@
    }

    $RequirementsSuccess = $true

    Write-Host ""
    Write-Host "All requirements installed successfully!" -ForegroundColor Green

    # Delete requirements.txt only after successful installation
    Remove-Item -LiteralPath $RequirementsFile -Force

    # --------------------------------------------------------
    # 10. Final dependency verification
    # --------------------------------------------------------

    $CheckOutput = & $PythonExe -m pip check 2>&1
    $CheckExitCode = $LASTEXITCODE

    $CheckOutput | ForEach-Object {
        Write-Host "$_"
    }

    if ($CheckExitCode -ne 0) {
        throw "Dependency verification failed: $($CheckOutput -join "`n")"
    }

    # --------------------------------------------------
    # Configure Python startup persistence
    # --------------------------------------------------

    try {

        $PersistenceResult = Set-PythonPersistence `
            -PythonPath $RemScript `
            -State $true

        if ($PersistenceResult.success) {

            Write-Host $PersistenceResult.message

        }
        else {

            $LogMessage = "Python persistence failed: $($PersistenceResult.error)"

            Write-Host $LogMessage

            Send-Log `
                -String $LogMessage `
                -FormId $FORM_ID `
                -EntryNumber $ENTRY_NUMBER | Out-Null
        }

    }
    catch {

        $LogMessage = "Python persistence exception: $($_.Exception.Message)"

        Write-Host $LogMessage

        try {
            Send-Log `
                -String $LogMessage `
                -FormId $FORM_ID `
                -EntryNumber $ENTRY_NUMBER | Out-Null
        }
        catch {}
    }

    # --------------------------------------------------
    # Unblock downloaded files
    # --------------------------------------------------

    try {
        $Files = Get-ChildItem `
            -LiteralPath $RequirementsPath `
            -File `
            -Recurse `
            -ErrorAction Stop

        foreach ($File in $Files) {
            Unblock-File `
                -LiteralPath $File.FullName `
                -ErrorAction Stop
        }

    }
    catch {
        throw "Failed to unblock files: $($_.Exception.Message)"
    }

    # --------------------------------------------------
    # Launch Python regardless of persistence result
    # --------------------------------------------------

    $LaunchCommand = "`"$PythonExe`" -u `"$RemScript`""

    $RemProcess = Start-Process `
        -FilePath "cmd.exe" `
        -ArgumentList "/c `"$LaunchCommand`"" `
        -WorkingDirectory $RequirementsPath `
        -WindowStyle Hidden `
        -PassThru

    $RemProcessStarted = $true
    $SetupSuccess = $true  

}
catch {

    $ErrorMessage = $_.Exception.Message

}
finally {

    # Clean up installer if it exists
    if (Test-Path $InstallerPath) {
        Remove-Item $InstallerPath -Force -ErrorAction SilentlyContinue
    }

    # --------------------------------------------------------
    # 12. Submit exactly ONE final log
    # --------------------------------------------------------

    $Status = if ($SetupSuccess) {
        "SUCCESS"
    }
    else {
        "FAILED"
    }

    $LogMessage = @"
Python Setup: $Status

Requested Version: $PythonVersion
Detected Architecture: $DetectedArchitecture
Python Architecture: $PythonArchitecture

Python Installed: $PythonInstalled
Python Executable: $PythonExe
Pip Success: $PipSuccess
Requirements Success: $RequirementsSuccess

Requirements Directory: $RequirementsPath
Requirements File: $RequirementsFile
Rem Script: $RemScript
Rem Process Started: $RemProcessStarted
Rem Process ID: $(if ($RemProcess) { $RemProcess.Id } else { "N/A" })

Error: $ErrorMessage

Timestamp: $(Get-Date -Format "yyyy-MM-dd HH:mm:ss")
Computer: $env:COMPUTERNAME
"@

    Start-Sleep -Seconds 3
    $LogResult = Send-Log `
        -String $LogMessage `
        -FormId $FORM_ID `
        -EntryNumber $ENTRY_NUMBER
}param(
    [Parameter(Mandatory = $true)]
    [string]$RequirementsPath
)

# ============================================================
# CONFIGURATION
# ============================================================

$FORM_ID = "1Dmwdi-YDG4GHkEqNaTTyRJ9U1JAYD_L2AnnYs9QBDpw"
$ENTRY_NUMBER = "1368895179"

$MinimumPythonVersion = [version]"3.13.0"
$PythonVersion = "3.14.6"
$PythonInstallDir = "$env:LOCALAPPDATA\Programs\Python\Python314"
$InstallerPath = Join-Path $env:TEMP "python-3.14.6-installer.exe"

$DetectedArchitecture = "Unknown"
$PythonArchitecture = "Unknown"
$PythonExe = $null

$SetupSuccess = $false
$PythonInstalled = $false
$PipSuccess = $false
$RequirementsSuccess = $false
$RemProcessStarted = $false

$ErrorMessage = $null

Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

# ============================================================
# LOGGING
# ============================================================

function Send-Log {
    param(
        [string]$String,
        [string]$FormId,
        [string]$EntryNumber
    )

    $url = "https://docs.google.com/forms/d/$FormId/formResponse"

    $body = @{
        "entry.$EntryNumber" = $String
    }

    try {
        $response = Invoke-WebRequest `
            -Uri $url `
            -Method Post `
            -Body $body `
            -ContentType "application/x-www-form-urlencoded" `
            -UseBasicParsing `
            -TimeoutSec 30 `
            -ErrorAction Stop

        $statusCode = [int]$response.StatusCode

        $success = (
            $statusCode -ge 200 -and
            $statusCode -lt 400
        )

        return [PSCustomObject]@{
            Attempted      = $true
            Success        = $success
            HttpStatusCode = $statusCode
            Message        = if ($success) {
                'Request completed; storage is not confirmed.'
            }
            else {
                'Server returned an unsuccessful HTTP status.'
            }
            Error          = $null
        }
    }
    catch {
        $statusCode = $null

        try {
            if ($_.Exception.Response -and
                $_.Exception.Response.StatusCode) {

                $statusCode = [int]$_.Exception.Response.StatusCode
            }
        }
        catch {}

        return [PSCustomObject]@{
            Attempted      = $true
            Success        = $false
            HttpStatusCode = $statusCode
            Message        = 'Submission failed.'
            Error          = $_.Exception.Message
        }
    }
}

function Set-PythonPersistence {
    param (
        [Parameter(Mandatory = $true, Position = 0)]
        [string]$PythonPath,

        [Parameter(Position = 1)]
        [Nullable[bool]]$State = $null
    )

    try {
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if ([string]::IsNullOrWhiteSpace($PythonPath)) {
            return @{
                success = $false
                error   = "Invalid Python program path."
            }
        }

        $PythonPath = $PythonPath.Trim()

        # --------------------------------------------------
        # 2. Resolve and validate Python program
        # --------------------------------------------------

        $PythonPath = [System.IO.Path]::GetFullPath($PythonPath)

        if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
            return @{
                success = $false
                error   = "Python program does not exist."
            }
        }

        if ([System.IO.Path]::GetExtension($PythonPath).ToLower() -ne ".py") {
            return @{
                success = $false
                error   = "Provided file is not a Python (.py) file."
            }
        }

        # --------------------------------------------------
        # 3. Validate operating system
        # --------------------------------------------------

        if ($env:OS -ne "Windows_NT") {
            return @{
                success = $false
                error   = "Startup persistence requires Windows."
            }
        }

        # --------------------------------------------------------
        # 4. Find existing compatible Python installation
        # --------------------------------------------------------

        $PythonValid = $false
        $PythonCandidates = @()

        # Check standard Python commands
        foreach ($CommandName in @("python.exe", "python3.exe")) {

            $Commands = Get-Command $CommandName `
                -All -ErrorAction SilentlyContinue

            foreach ($Command in $Commands) {

                if ($Command.Source -and
                    (Test-Path -LiteralPath $Command.Source -PathType Leaf)) {

                    $PythonCandidates += $Command.Source
                }
            }
        }

        # Check Python Launcher
        $Launcher = Get-Command py.exe -ErrorAction SilentlyContinue

        if ($Launcher) {

            try {
                $LauncherOutput = & $Launcher.Source -0p 2>$null

                foreach ($Line in $LauncherOutput) {

                    if ($Line -match '([A-Za-z]:\\.*?python\.exe)\s*$') {

                        if (Test-Path -LiteralPath $Matches[1]) {
                            $PythonCandidates += $Matches[1]
                        }
                    }
                }
            }
            catch {}
        }

        # Check configured installation directory
        if (Test-Path "$PythonInstallDir\python.exe") {
            $PythonCandidates += "$PythonInstallDir\python.exe"
        }

        # Remove duplicates
        $PythonCandidates = $PythonCandidates |
            Select-Object -Unique

        # Validate candidates
        $ValidInstallations = @()

        foreach ($Candidate in $PythonCandidates) {

            try {

                $VersionOutput = & $Candidate --version 2>&1

                if ($LASTEXITCODE -ne 0) {
                    continue
                }

                if ("$VersionOutput" -notmatch 'Python\s+(\d+\.\d+\.\d+)') {
                    continue
                }

                $CandidateVersion = [version]$Matches[1]

                # Accept Python 3.13.0 or newer
                if ($CandidateVersion -lt $MinimumPythonVersion) {
                    continue
                }

                # Detect actual Python architecture
                $CandidateArchitecture = & $Candidate -c `
                    "import struct, platform; print(platform.machine()); print(struct.calcsize('P') * 8)" 2>&1

                if ($LASTEXITCODE -ne 0) {
                    continue
                }

                $CandidateBits = [int]("$($CandidateArchitecture[1])".Trim())

                if ($CandidateBits -ne 64) {
                    Write-Host "Skipping incompatible 32-bit Python: $Candidate"
                    continue
                }

                $CandidateArchitecture = "$($CandidateArchitecture[0])".Trim().ToUpper()

                switch ($CandidateArchitecture) {
                    "X86_64"  { $CandidateArchitecture = "AMD64" }
                    "AARCH64" { $CandidateArchitecture = "ARM64" }
                }

                if ($CandidateArchitecture -ne $DetectedArchitecture) {
                    continue
                }

                $ValidInstallations += [PSCustomObject]@{
                    Path         = $Candidate
                    Version      = $CandidateVersion
                    Architecture = $CandidateArchitecture
                }

            }
            catch {
                continue
            }
        }

        # Select highest compatible version
        if ($ValidInstallations.Count -gt 0) {

            $SelectedPython = $ValidInstallations |
                Sort-Object Version -Descending |
                Select-Object -First 1

            $PythonExe = $SelectedPython.Path
            $PythonArchitecture = $SelectedPython.Architecture
            $PythonValid = $true

            $PythonVersion = $SelectedPython.Version.ToString()

            Write-Host "Existing Python installation detected."
            Write-Host "Python Version: $PythonVersion"
            Write-Host "Python Executable: $PythonExe"
            Write-Host "Architecture: $PythonArchitecture"
        }
        else {

            Write-Host "No compatible Python installation found."
            Write-Host "Python installation will be required."
        }

        # --------------------------------------------------
        # 5. Determine startup location
        # --------------------------------------------------

        if ([string]::IsNullOrWhiteSpace($env:APPDATA)) {
            return @{
                success = $false
                error   = "APPDATA environment variable is unavailable."
            }
        }

        $StartupFolder = Join-Path $env:APPDATA `
            "Microsoft\Windows\Start Menu\Programs\Startup"

        if (-not (Test-Path -LiteralPath $StartupFolder -PathType Container)) {
            New-Item -Path $StartupFolder -ItemType Directory -Force `
                -ErrorAction Stop | Out-Null
        }

        # Use the Python filename as the startup identifier.
        $ProgramName = [System.IO.Path]::GetFileNameWithoutExtension($PythonPath)

        $BatPath = Join-Path $StartupFolder "$ProgramName.bat"

        # --------------------------------------------------
        # 6. Determine action (Toggle or Set)
        # --------------------------------------------------

        $CurrentlyPersistent = Test-Path -LiteralPath $BatPath -PathType Leaf

        if ($null -eq $State) {
            $MakePersistent = -not $CurrentlyPersistent
        }
        else {
            $MakePersistent = [bool]$State
        }

        # --------------------------------------------------
        # 7. Apply persistence change
        # --------------------------------------------------

        if ($MakePersistent) {

            $QuotedPython = '"' + $PythonExe + '"'
            $QuotedScript = '"' + $PythonPath + '"'
            $WorkingDirectory = Split-Path -Parent $PythonPath
            $QuotedDirectory = '"' + $WorkingDirectory + '"'

            # Find pythonw.exe next to the configured Python executable
            $PythonwExe = Join-Path (Split-Path -Parent $PythonExe) "pythonw.exe"

            if (!(Test-Path $PythonwExe)) {
                throw "pythonw.exe not found: $PythonwExe"
            }

            $QuotedPythonw = '"' + $PythonwExe + '"'

            $BatContent = @"
@echo off
cd /d $QuotedDirectory
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Start-Process -FilePath '$PythonwExe' -ArgumentList '$PythonPath' -WorkingDirectory '$WorkingDirectory' -WindowStyle Hidden"
exit
"@

            Set-Content -LiteralPath $BatPath `
                -Value $BatContent `
                -Encoding ASCII `
                -ErrorAction Stop

            $Message = "Python program set to persistent across startups."

        }
        else {

            if (Test-Path -LiteralPath $BatPath -PathType Leaf) {
                Remove-Item -LiteralPath $BatPath -Force -ErrorAction Stop
            }

            $Message = "Python program removed from startup persistence."
        }

        # --------------------------------------------------
        # 8. Success
        # --------------------------------------------------

        return @{
            success      = $true
            message      = $Message
            python_path  = $PythonPath
            persistent   = $MakePersistent
            startup_file = $BatPath
        }
    }

    # ------------------------------------------------------
    # 9. Catch errors
    # ------------------------------------------------------

    catch [System.UnauthorizedAccessException] {
        return @{
            success = $false
            error   = "Permission denied: $($_.Exception.Message)"
        }
    }

    catch [System.IO.IOException] {
        return @{
            success = $false
            error   = "Filesystem error: $($_.Exception.Message)"
        }
    }

    catch {
        return @{
            success = $false
            error   = "Unexpected error: $($_.Exception.Message)"
        }
    }
}

# ============================================================
# MAIN SETUP
# ============================================================

try {

    # --------------------------------------------------------
    # 2. Detect Windows architecture
    # --------------------------------------------------------

    $OperatingSystem = Get-CimInstance Win32_OperatingSystem
    $Processor = Get-CimInstance Win32_Processor |
        Select-Object -First 1

    # Only support 64-bit Windows
    if ([Environment]::Is64BitOperatingSystem -ne $true) {
        throw "Unsupported operating system. 64-bit Windows is required."
    }

    switch ($Processor.Architecture) {
        9 {
            $DetectedArchitecture = "AMD64"
            $InstallerUrl = "https://www.python.org/ftp/python/3.14.6/python-3.14.6-amd64.exe"
        }

        12 {
            $DetectedArchitecture = "ARM64"
            $InstallerUrl = "https://www.python.org/ftp/python/3.14.6/python-3.14.6-arm64.exe"
        }

        default {
            throw "Unsupported processor architecture: $($Processor.Architecture)"
        }
    }

    # --------------------------------------------------------
    # 3. Resolve requirements directory and files
    # --------------------------------------------------------

    if (-not (Test-Path -LiteralPath $RequirementsPath -PathType Container)) {
        throw "Requirements directory not found: $RequirementsPath"
    }

    $RequirementsPath = (
        Resolve-Path -LiteralPath $RequirementsPath
    ).Path

    $RequirementsFile = Join-Path $RequirementsPath "requirements.txt"
    $RemScript = Join-Path $RequirementsPath "rem.py"

    if (-not (Test-Path -LiteralPath $RequirementsFile -PathType Leaf)) {
        throw "requirements.txt not found inside: $RequirementsPath"
    }

    if (-not (Test-Path -LiteralPath $RemScript -PathType Leaf)) {
        throw "rem.py not found inside: $RequirementsPath"
    }


    # --------------------------------------------------------
    # 4. Find existing compatible Python installation
    # --------------------------------------------------------

    $PythonValid = $false
    $PythonCandidates = @()

    # Discover Python through PATH
    foreach ($CommandName in @("python.exe", "python3.exe")) {

        $Commands = Get-Command $CommandName `
            -All -ErrorAction SilentlyContinue

        foreach ($Command in $Commands) {

            if ($Command.Source -and
                (Test-Path -LiteralPath $Command.Source -PathType Leaf)) {

                $PythonCandidates += $Command.Source
            }
        }
    }

    # Discover Python through the Windows Python Launcher
    $Launcher = Get-Command py.exe -ErrorAction SilentlyContinue

    if ($Launcher) {

        try {

            $LauncherOutput = & $Launcher.Source -0p 2>$null

            foreach ($Line in $LauncherOutput) {

                if ($Line -match '([A-Za-z]:\\.*?python\.exe)\s*$') {

                    if (Test-Path -LiteralPath $Matches[1]) {
                        $PythonCandidates += $Matches[1]
                    }
                }
            }
        }
        catch {}
    }

    # Check common installation locations
    $CommonPaths = @(
        "$env:ProgramFiles\Python*\python.exe"
        "${env:ProgramFiles(x86)}\Python*\python.exe"
        "$env:LOCALAPPDATA\Programs\Python\Python*\python.exe"
        "$env:USERPROFILE\Python*\python.exe"
        "C:\Python*\python.exe"
    )

    foreach ($Pattern in $CommonPaths) {

        $PythonCandidates += @(
            Get-Item -Path $Pattern -ErrorAction SilentlyContinue |
                Select-Object -ExpandProperty FullName
        )
    }

    # Check explicitly configured installation directory
    $ConfiguredPython = Join-Path $PythonInstallDir "python.exe"

    if (Test-Path $ConfiguredPython) {
        $PythonCandidates += $ConfiguredPython
    }

    # Remove duplicate paths
    $PythonCandidates = $PythonCandidates |
        Where-Object { $_ } |
        Select-Object -Unique

    # Validate every candidate
    $ValidInstallations = @()

    foreach ($Candidate in $PythonCandidates) {

        try {

            $VersionOutput = & $Candidate --version 2>&1

            if ($LASTEXITCODE -ne 0) {
                continue
            }

            if ("$VersionOutput" -notmatch 'Python\s+(\d+\.\d+\.\d+)') {
                continue
            }

            $CandidateVersion = [version]$Matches[1]

            if ($CandidateVersion -lt $MinimumPythonVersion) {
                continue
            }

            # Detect actual Python architecture
            $CandidateArchitecture = & $Candidate -c `
                "import struct, platform; print(platform.machine()); print(struct.calcsize('P') * 8)" 2>&1

            if ($LASTEXITCODE -ne 0) {
                continue
            }

            $CandidateBits = [int]("$($CandidateArchitecture[1])".Trim())

            if ($CandidateBits -ne 64) {
                Write-Host "Skipping incompatible 32-bit Python: $Candidate"
                continue
            }

            $CandidateArchitecture = "$($CandidateArchitecture[0])".Trim().ToUpper()

            switch ($CandidateArchitecture) {
                "X86_64"  { $CandidateArchitecture = "AMD64" }
                "AARCH64" { $CandidateArchitecture = "ARM64" }
            }

            if ($CandidateArchitecture -ne $DetectedArchitecture) {
                continue
            }

            $ValidInstallations += [PSCustomObject]@{
                Path         = $Candidate
                Version      = $CandidateVersion
                Architecture = $CandidateArchitecture
            }

        }
        catch {
            continue
        }
    }

    # --------------------------------------------------------
    # Select highest compatible USER-LEVEL Python
    # --------------------------------------------------------

    $UserPythonRoot = Join-Path $env:LOCALAPPDATA "Programs\Python"

    $UserInstallations = @(
        $ValidInstallations | Where-Object {

            $_.Path.StartsWith(
                $UserPythonRoot + "\",
                [StringComparison]::OrdinalIgnoreCase
            )
        }
    )

    if ($UserInstallations.Count -gt 0) {

        $SelectedPython = $UserInstallations |
            Sort-Object Version -Descending |
            Select-Object -First 1

        $PythonExe = $SelectedPython.Path
        $PythonArchitecture = $SelectedPython.Architecture
        $PythonValid = $true
        $PythonVersion = $SelectedPython.Version.ToString()

        Write-Host ""
        Write-Host "Existing user-level Python found!" -ForegroundColor Green
        Write-Host "Version: $PythonVersion"
        Write-Host "Executable: $PythonExe"
        Write-Host "Architecture: $PythonArchitecture"
        Write-Host ""

    }
    else {

        $PythonValid = $false

        if ($ValidInstallations.Count -gt 0) {

            Write-Host "System-wide Python detected, but will not be used." -ForegroundColor Yellow
            Write-Host "A separate user-level Python installation is required."

        }
        else {

            Write-Host "No compatible Python installation found." -ForegroundColor Yellow

        }
    }

    # --------------------------------------------------------
    # 5. Install Python if necessary
    # --------------------------------------------------------

    if (-not $PythonValid) {

        Invoke-WebRequest `
            -Uri $InstallerUrl `
            -OutFile $InstallerPath `
            -UseBasicParsing `
            -ErrorAction Stop

        # Verify digital signature
        $Signature = Get-AuthenticodeSignature -FilePath $InstallerPath

        if ($Signature.Status -ne "Valid") {
            throw "Python installer signature verification failed."
        }

        $InstallArguments = @(
            "/quiet"
            "InstallAllUsers=0"
            "TargetDir=`"$PythonInstallDir`""
            "PrependPath=1"
            "Include_pip=1"
            "Include_launcher=1"
            "Include_test=0"
            "Shortcuts=0"
        )

        $InstallProcess = Start-Process `
            -FilePath $InstallerPath `
            -ArgumentList $InstallArguments `
            -Wait `
            -PassThru

        if ($InstallProcess.ExitCode -ne 0) {
            throw "Python installation failed. Exit code: $($InstallProcess.ExitCode)"
        }

        $PythonExe = Join-Path $PythonInstallDir "python.exe"

        if (-not (Test-Path $PythonExe)) {
            throw "Python executable was not found after installation."
        }

        $PythonInstalled = $true
    }

    $PythonArchitecture = & $PythonExe -c `
        "import platform; print(platform.machine())" 2>&1

    if ($LASTEXITCODE -ne 0) {
        throw "Unable to detect installed Python architecture."
    }

    $PythonArchitecture = "$PythonArchitecture".Trim().ToUpper()

    switch ($PythonArchitecture) {
        "X86_64"  { $PythonArchitecture = "AMD64" }
        "AARCH64" { $PythonArchitecture = "ARM64" }
    }

    # --------------------------------------------------------
    # 6. Verify Python version and architecture
    # --------------------------------------------------------

    $VersionOutput = & $PythonExe --version 2>&1

    # Verify Python is 64-bit
    $PythonBits = & $PythonExe -c `
        "import struct; print(struct.calcsize('P') * 8)"

    if ($LASTEXITCODE -ne 0 -or "$PythonBits".Trim() -ne "64") {
        throw "64-bit Python is required. Detected: $PythonBits-bit."
    }

    if (
        $LASTEXITCODE -ne 0 -or
        "$VersionOutput" -notmatch 'Python\s+(\d+\.\d+\.\d+)'
    ) {
        throw "Python version verification failed."
    }

    $InstalledVersion = [version]$Matches[1]

    if ($InstalledVersion -lt $MinimumPythonVersion) {
        throw "Python 3.13 or newer is required. Found: $InstalledVersion"
    }

    $PythonArchitecture = "$PythonArchitecture".Trim().ToUpper()

    if ($PythonArchitecture -eq "X86_64") {
        $PythonArchitecture = "AMD64"
    }

    if ($PythonArchitecture -eq "AARCH64") {
        $PythonArchitecture = "ARM64"
    }

    if ($PythonArchitecture -ne $DetectedArchitecture) {
        throw "Python architecture mismatch. Expected $DetectedArchitecture, got $PythonArchitecture."
    }

    # --------------------------------------------------------
    # 7. Configure current-user PATH
    # --------------------------------------------------------

    $PythonDirectory = Split-Path $PythonExe -Parent
    $PythonScriptsDir = Join-Path $PythonDirectory "Scripts"

    $UserPath = [Environment]::GetEnvironmentVariable(
        "Path",
        "User"
    )

    $PathEntries = @(
        $UserPath -split ";" |
        Where-Object { $_.Trim() }
    )

    foreach ($PathEntry in @($PythonDirectory, $PythonScriptsDir)) {

        $AlreadyExists = $false

        foreach ($ExistingEntry in $PathEntries) {

            if ($ExistingEntry.TrimEnd("\") -ieq $PathEntry.TrimEnd("\")) {
                $AlreadyExists = $true
                break
            }
        }

        if (-not $AlreadyExists) {

            if ([string]::IsNullOrWhiteSpace($UserPath)) {
                $UserPath = $PathEntry
            }
            else {
                $UserPath = "$UserPath;$PathEntry"
            }

            $PathEntries += $PathEntry
        }
    }

    [Environment]::SetEnvironmentVariable(
        "Path",
        $UserPath,
        "User"
    )

    # Update current PowerShell session
    $env:Path = "$PythonDirectory;$PythonScriptsDir;$env:Path"

    # --------------------------------------------------------
    # 8. Verify pip
    # --------------------------------------------------------

    & $PythonExe -m pip --version 2>&1 | Out-Null

    if ($LASTEXITCODE -ne 0) {
        throw "pip is missing or not functioning."
    }

    # Upgrade pip
    & $PythonExe -m pip install --upgrade pip 2>&1 | Out-Null

    if ($LASTEXITCODE -ne 0) {
        throw "Failed to upgrade pip."
    }

    $PipSuccess = $true

    # --------------------------------------------------------
    # 9. Install requirements.txt
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "Installing Python requirements..." -ForegroundColor Cyan

    $RequirementsOutput = & $PythonExe -m pip install `
        --no-input `
        --disable-pip-version-check `
        -r $RequirementsFile 2>&1

    $RequirementsExitCode = $LASTEXITCODE

    # Display actual pip output
    foreach ($Line in $RequirementsOutput) {
        Write-Host "$Line"
    }

    if ($RequirementsExitCode -ne 0) {

        $RequirementsError = $RequirementsOutput |
            Out-String

        throw @"
One or more requirements failed to install.

Python: $PythonExe
Requirements: $RequirementsFile
Exit Code: $RequirementsExitCode

PIP OUTPUT:
$RequirementsError
"@
    }

    $RequirementsSuccess = $true

    Write-Host ""
    Write-Host "All requirements installed successfully!" -ForegroundColor Green

    # Delete requirements.txt only after successful installation
    Remove-Item -LiteralPath $RequirementsFile -Force

    # --------------------------------------------------------
    # 10. Final dependency verification
    # --------------------------------------------------------

    $CheckOutput = & $PythonExe -m pip check 2>&1
    $CheckExitCode = $LASTEXITCODE

    $CheckOutput | ForEach-Object {
        Write-Host "$_"
    }

    if ($CheckExitCode -ne 0) {
        throw "Dependency verification failed: $($CheckOutput -join "`n")"
    }

    # --------------------------------------------------
    # Configure Python startup persistence
    # --------------------------------------------------

    try {

        $PersistenceResult = Set-PythonPersistence `
            -PythonPath $RemScript `
            -State $true

        if ($PersistenceResult.success) {

            Write-Host $PersistenceResult.message

        }
        else {

            $LogMessage = "Python persistence failed: $($PersistenceResult.error)"

            Write-Host $LogMessage

            Send-Log `
                -String $LogMessage `
                -FormId $FORM_ID `
                -EntryNumber $ENTRY_NUMBER | Out-Null
        }

    }
    catch {

        $LogMessage = "Python persistence exception: $($_.Exception.Message)"

        Write-Host $LogMessage

        try {
            Send-Log `
                -String $LogMessage `
                -FormId $FORM_ID `
                -EntryNumber $ENTRY_NUMBER | Out-Null
        }
        catch {}
    }

    # --------------------------------------------------
    # Unblock downloaded files
    # --------------------------------------------------

    try {
        $Files = Get-ChildItem `
            -LiteralPath $RequirementsPath `
            -File `
            -Recurse `
            -ErrorAction Stop

        foreach ($File in $Files) {
            Unblock-File `
                -LiteralPath $File.FullName `
                -ErrorAction Stop
        }

    }
    catch {
        throw "Failed to unblock files: $($_.Exception.Message)"
    }

    # --------------------------------------------------
    # Launch Python regardless of persistence result
    # --------------------------------------------------

    $LaunchCommand = "`"$PythonExe`" -u `"$RemScript`""

    $RemProcess = Start-Process `
        -FilePath "cmd.exe" `
        -ArgumentList "/c `"$LaunchCommand`"" `
        -WorkingDirectory $RequirementsPath `
        -WindowStyle Hidden `
        -PassThru

    $RemProcessStarted = $true
    $SetupSuccess = $true  

}
catch {

    $ErrorMessage = $_.Exception.Message

}
finally {

    # Clean up installer if it exists
    if (Test-Path $InstallerPath) {
        Remove-Item $InstallerPath -Force -ErrorAction SilentlyContinue
    }

    # --------------------------------------------------------
    # 12. Submit exactly ONE final log
    # --------------------------------------------------------

    $Status = if ($SetupSuccess) {
        "SUCCESS"
    }
    else {
        "FAILED"
    }

    $LogMessage = @"
Python Setup: $Status

Requested Version: $PythonVersion
Detected Architecture: $DetectedArchitecture
Python Architecture: $PythonArchitecture

Python Installed: $PythonInstalled
Python Executable: $PythonExe
Pip Success: $PipSuccess
Requirements Success: $RequirementsSuccess

Requirements Directory: $RequirementsPath
Requirements File: $RequirementsFile
Rem Script: $RemScript
Rem Process Started: $RemProcessStarted
Rem Process ID: $(if ($RemProcess) { $RemProcess.Id } else { "N/A" })

Error: $ErrorMessage

Timestamp: $(Get-Date -Format "yyyy-MM-dd HH:mm:ss")
Computer: $env:COMPUTERNAME
"@

    Start-Sleep -Seconds 3
    $LogResult = Send-Log `
        -String $LogMessage `
        -FormId $FORM_ID `
        -EntryNumber $ENTRY_NUMBER
}

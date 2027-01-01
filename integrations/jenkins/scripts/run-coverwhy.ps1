# PowerShell helper for running CoverWhy in Jenkins Windows agents.
# Pinned wheel: coverwhy==0.8.0
# Wheel SHA-256: e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b
# Note: Static-checked only when pwsh is unavailable in the test environment.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$CwVersion = '0.8.0'
$CwWheelSha256 = 'e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b'
$Provider = if ($env:CW_PROVIDER) { $env:CW_PROVIDER } else { 'jenkins' }
$PythonBin = if ($env:COVERWHY_PYTHON) { $env:COVERWHY_PYTHON } else { 'python3' }

$ReportKind = if ($env:CW_REPORT_KIND) { $env:CW_REPORT_KIND } else { 'coverage' }
$BaseReport = if ($env:CW_BASE_REPORT) { $env:CW_BASE_REPORT } else { '' }
$HeadReport = if ($env:CW_HEAD_REPORT) { $env:CW_HEAD_REPORT } else { '' }
$JunitBase = if ($env:CW_JUNIT_BASE) { $env:CW_JUNIT_BASE } else { '' }
$JunitHead = if ($env:CW_JUNIT_HEAD) { $env:CW_JUNIT_HEAD } else { '' }
$Format = if ($env:CW_FORMAT) { $env:CW_FORMAT } else { 'auto' }
$Mode = if ($env:CW_MODE) { $env:CW_MODE } else { 'advisory' }
$StrictScope = if ($env:CW_STRICT_SCOPE) { $env:CW_STRICT_SCOPE } else { 'false' }
$MinCoverage = if ($env:CW_MIN_COVERAGE) { $env:CW_MIN_COVERAGE } else { '' }
$MaxDropPp = if ($env:CW_MAX_DROP_PP) { $env:CW_MAX_DROP_PP } else { '' }
$FailOnTestRegression = if ($env:CW_FAIL_ON_TEST_REGRESSION) { $env:CW_FAIL_ON_TEST_REGRESSION } else { 'false' }
$OutDir = if ($env:CW_OUT_DIR) { $env:CW_OUT_DIR } else { 'coverwhy-artifacts' }
$BaselineRef = if ($env:CW_BASELINE_REF) { $env:CW_BASELINE_REF } elseif ($env:CHANGE_TARGET) { $env:CHANGE_TARGET } else { '' }

$Errors = New-Object System.Collections.Generic.List[string]
function Add-CwError([string]$Message) {
    $Errors.Add($Message)
    [Console]::Error.WriteLine("ERROR: $Message")
}

function Get-EffectiveExit([int]$NativeCode, [string]$DiagStatus, $CovCode, $JunitCode) {
    if ($NativeCode -ne 0) {
        if ($NativeCode -gt 255 -or $NativeCode -lt 0) { return 1 }
        return $NativeCode
    }
    if ($DiagStatus -in @('invalid_input', 'missing_artifact', 'coverage_error', 'junit_error')) {
        return 2
    }
    if ($Mode -eq 'strict') {
        if (($null -ne $CovCode -and $CovCode -ne 0) -or ($null -ne $JunitCode -and $JunitCode -ne 0)) {
            return 1
        }
    }
    return 0
}

function Write-CwStatus([string]$DiagStatus, $CovCode, $JunitCode, [int]$NativeCode, [int]$EffCode) {
    if (-not (Test-Path -LiteralPath $OutDir)) {
        New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
    }
    $Payload = [ordered]@{
        schema = 'coverwhy-provider-status-v1'
        provider = $Provider
        coverwhy_version = $CwVersion
        wheel_sha256 = $CwWheelSha256
        report_kind = $ReportKind
        mode = $Mode
        format = $Format
        native_exit_code = $NativeCode
        coverage_exit_code = $CovCode
        junit_exit_code = $JunitCode
        diagnostic_status = $DiagStatus
        effective_exit_code = $EffCode
        baseline_ref = $BaselineRef
        errors = @($Errors)
    }
    $Json = $Payload | ConvertTo-Json -Depth 4
    Set-Content -LiteralPath (Join-Path $OutDir 'status.json') -Value $Json -Encoding UTF8
}

$NativeExitCode = 0
$NativeRaw = if ($null -ne $env:NATIVE_EXIT_CODE) { $env:NATIVE_EXIT_CODE.Trim() } else { '' }
if ($NativeRaw -ne '') {
    if ($NativeRaw -notmatch '^[0-9]+$') {
        Add-CwError 'invalid NATIVE_EXIT_CODE value'
        exit 2
    }
    [int]$ParsedNative = 0
    if ([int]::TryParse($NativeRaw, [ref]$ParsedNative) -and $ParsedNative -le 255) {
        $NativeExitCode = $ParsedNative
    } else {
        $NativeExitCode = 1
    }
}

function Test-SafePath([string]$Label, [string]$Value) {
    if ($Value -match "[\r\n]") {
        Add-CwError "invalid control character in $Label"
        return $false
    }
    if ($Value -match '(^|[\\/])\.\.([\\/]|$)') {
        Add-CwError "path traversal rejected for $Label"
        return $false
    }
    return $true
}

if (-not (Test-SafePath 'out_dir' $OutDir) -or $OutDir.StartsWith('-')) {
    $Eff = Get-EffectiveExit $NativeExitCode 'invalid_input' $null $null
    exit $Eff
}

$Invalid = $false
if ($ReportKind -notin @('coverage', 'junit', 'both')) { Add-CwError "invalid report_kind: $ReportKind"; $Invalid = $true }
if ($Format -notin @('auto', 'go', 'coverage-py', 'lcov', 'cobertura', 'jacoco', 'clover')) { Add-CwError "invalid format: $Format"; $Invalid = $true }
if ($Mode -notin @('advisory', 'strict')) { Add-CwError "invalid mode: $Mode"; $Invalid = $true }
if ($StrictScope -notin @('true', 'false')) { Add-CwError "invalid strict_scope: $StrictScope"; $Invalid = $true }
if ($FailOnTestRegression -notin @('true', 'false')) { Add-CwError "invalid fail_on_test_regression: $FailOnTestRegression"; $Invalid = $true }
if ($MinCoverage -ne '' -and $MinCoverage -notmatch '^[0-9]+(\.[0-9]+)?$') { Add-CwError "invalid min_coverage: $MinCoverage"; $Invalid = $true }
if ($MaxDropPp -ne '' -and $MaxDropPp -notmatch '^[0-9]+(\.[0-9]+)?$') { Add-CwError "invalid max_drop_pp: $MaxDropPp"; $Invalid = $true }
if ($ReportKind -eq 'coverage' -and ($JunitBase -ne '' -or $JunitHead -ne '')) { Add-CwError 'junit_base/junit_head supplied with report_kind=coverage'; $Invalid = $true }
if ($ReportKind -eq 'junit' -and ($BaseReport -ne '' -or $HeadReport -ne '')) { Add-CwError 'base_report/head_report supplied with report_kind=junit'; $Invalid = $true }

if ($Invalid) {
    $Eff = Get-EffectiveExit $NativeExitCode 'invalid_input' $null $null
    Write-CwStatus 'invalid_input' $null $null $NativeExitCode $Eff
    exit $Eff
}

function Resolve-Artifact([string]$Label, [string]$Value) {
    if ($Value -eq '') {
        Add-CwError "missing $Label (empty path)"
        return @{ ok = $false; kind = 'missing'; path = '' }
    }
    if (-not (Test-SafePath $Label $Value)) {
        return @{ ok = $false; kind = 'invalid'; path = '' }
    }
    $Full = [System.IO.Path]::GetFullPath($Value)
    if (-not (Test-Path -LiteralPath $Full)) {
        Add-CwError "missing ${Label}: $Value"
        return @{ ok = $false; kind = 'missing'; path = '' }
    }
    $Item = Get-Item -LiteralPath $Full -Force
    if ($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        Add-CwError "symlink/reparse point rejected for ${Label}: $Value"
        return @{ ok = $false; kind = 'invalid'; path = '' }
    }
    if (-not $Item.PSIsContainer -and $Item.Length -le 0) {
        Add-CwError "empty ${Label}: $Value"
        return @{ ok = $false; kind = 'missing'; path = '' }
    }
    return @{ ok = $true; kind = 'ok'; path = $Full }
}

$Missing = $false
$AbsBase = ''; $AbsHead = ''; $AbsJunitBase = ''; $AbsJunitHead = ''
if ($ReportKind -in @('coverage', 'both')) {
    $r1 = Resolve-Artifact 'base_report' $BaseReport
    $r2 = Resolve-Artifact 'head_report' $HeadReport
    if (-not $r1.ok) { if ($r1.kind -eq 'invalid') { $Invalid = $true } else { $Missing = $true } } else { $AbsBase = $r1.path }
    if (-not $r2.ok) { if ($r2.kind -eq 'invalid') { $Invalid = $true } else { $Missing = $true } } else { $AbsHead = $r2.path }
}
if ($ReportKind -in @('junit', 'both')) {
    $r3 = Resolve-Artifact 'junit_base' $JunitBase
    $r4 = Resolve-Artifact 'junit_head' $JunitHead
    if (-not $r3.ok) { if ($r3.kind -eq 'invalid') { $Invalid = $true } else { $Missing = $true } } else { $AbsJunitBase = $r3.path }
    if (-not $r4.ok) { if ($r4.kind -eq 'invalid') { $Invalid = $true } else { $Missing = $true } } else { $AbsJunitHead = $r4.path }
}

if ($Invalid) {
    $Eff = Get-EffectiveExit $NativeExitCode 'invalid_input' $null $null
    Write-CwStatus 'invalid_input' $null $null $NativeExitCode $Eff
    exit $Eff
}
if ($Missing) {
    $Eff = Get-EffectiveExit $NativeExitCode 'missing_artifact' $null $null
    Write-CwStatus 'missing_artifact' $null $null $NativeExitCode $Eff
    exit $Eff
}

$TmpVenv = $null
try {
    $CwBin = $env:COVERWHY_BIN
    $CwTestsBin = $env:COVERWHY_TESTS_BIN
    if (-not $CwBin) {
        $TmpVenv = Join-Path ([System.IO.Path]::GetTempPath()) ("coverwhy-" + [System.Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $TmpVenv -Force | Out-Null
        $ReqFile = Join-Path $TmpVenv 'requirements.txt'
        Set-Content -LiteralPath $ReqFile -Value "coverwhy==$CwVersion --hash=sha256:$CwWheelSha256" -Encoding ASCII
        $VenvDir = Join-Path $TmpVenv 'venv'
        & $PythonBin -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) { throw "python venv creation failed (exit $LASTEXITCODE)" }
        $VenvPy = Join-Path $VenvDir 'Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $VenvPy)) { $VenvPy = Join-Path $VenvDir 'bin/python' }
        & $VenvPy -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r $ReqFile
        if ($LASTEXITCODE -ne 0) { throw "pinned pip install failed (exit $LASTEXITCODE)" }
        $CwBin = Join-Path $VenvDir 'Scripts\coverwhy.exe'
        if (-not (Test-Path -LiteralPath $CwBin)) { $CwBin = Join-Path $VenvDir 'bin/coverwhy' }
        $CwTestsBin = Join-Path $VenvDir 'Scripts\coverwhy-tests.exe'
        if (-not (Test-Path -LiteralPath $CwTestsBin)) { $CwTestsBin = Join-Path $VenvDir 'bin/coverwhy-tests' }
    } elseif (-not $CwTestsBin) {
        $ParentDir = Split-Path -Parent $CwBin
        $SiblingExe = Join-Path $ParentDir 'coverwhy-tests.exe'
        $Sibling = Join-Path $ParentDir 'coverwhy-tests'
        if (Test-Path -LiteralPath $SiblingExe) { $CwTestsBin = $SiblingExe }
        elseif (Test-Path -LiteralPath $Sibling) { $CwTestsBin = $Sibling }
    }

    if (-not (Test-Path -LiteralPath $OutDir)) {
        New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
    }

    $CovRc = $null
    $JunitRc = $null
    $PrevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($ReportKind -in @('coverage', 'both')) {
            $CovArgs = @('--json')
            if ($Format -ne 'auto') { $CovArgs += @('--format', $Format) }
            if ($StrictScope -eq 'true') { $CovArgs += '--strict-scope' }
            if ($MinCoverage -ne '') { $CovArgs += @('--min-coverage', $MinCoverage) }
            if ($MaxDropPp -ne '') { $CovArgs += @('--max-drop-pp', $MaxDropPp) }
            $CovArgs += @('--', $AbsBase, $AbsHead)
            & $CwBin @CovArgs 2> (Join-Path $OutDir 'coverage.stderr.txt') | Out-File -LiteralPath (Join-Path $OutDir 'coverage.json') -Encoding utf8
            $CovRc = $LASTEXITCODE
        }

        if ($ReportKind -in @('junit', 'both')) {
            if (-not $CwTestsBin -or -not (Test-Path -LiteralPath $CwTestsBin)) {
                Add-CwError 'coverwhy-tests binary not found'
                $Eff = Get-EffectiveExit $NativeExitCode 'junit_error' $CovRc 2
                Write-CwStatus 'junit_error' $CovRc 2 $NativeExitCode $Eff
                exit $Eff
            }
            & $CwTestsBin compare --markdown -- $AbsJunitBase $AbsJunitHead 2> (Join-Path $OutDir 'junit.stderr.txt') | Out-File -LiteralPath (Join-Path $OutDir 'junit.md') -Encoding utf8
            $MdRc = $LASTEXITCODE
            & $CwTestsBin compare --json -- $AbsJunitBase $AbsJunitHead 2>> (Join-Path $OutDir 'junit.stderr.txt') | Out-File -LiteralPath (Join-Path $OutDir 'junit.json') -Encoding utf8
            $JsonRc = $LASTEXITCODE
            $GateRc = 0
            if ($FailOnTestRegression -eq 'true' -and $MdRc -eq 0 -and $JsonRc -eq 0) {
                & $CwTestsBin --comparable --fail-on-regression -- $AbsJunitBase $AbsJunitHead 2>> (Join-Path $OutDir 'junit.stderr.txt') | Out-File -LiteralPath (Join-Path $OutDir 'junit-gate.txt') -Encoding utf8
                $GateRc = $LASTEXITCODE
            }
            if ($MdRc -ge 2 -or $JsonRc -ge 2 -or $GateRc -ge 2) { $JunitRc = 2 }
            elseif ($GateRc -ne 0) { $JunitRc = $GateRc }
            elseif ($MdRc -ne 0) { $JunitRc = $MdRc }
            else { $JunitRc = $JsonRc }
        }
    } finally {
        $ErrorActionPreference = $PrevEap
    }

    $DiagStatus = 'ok'
    if ($null -ne $CovRc -and $CovRc -ge 2) { $DiagStatus = 'coverage_error' }
    elseif ($null -ne $JunitRc -and $JunitRc -ge 2) { $DiagStatus = 'junit_error' }
    elseif ($null -ne $CovRc -and $CovRc -ne 0) { $DiagStatus = 'coverage_failed' }
    elseif ($null -ne $JunitRc -and $JunitRc -ne 0) { $DiagStatus = 'junit_failed' }

    $Eff = Get-EffectiveExit $NativeExitCode $DiagStatus $CovRc $JunitRc
    Write-CwStatus $DiagStatus $CovRc $JunitRc $NativeExitCode $Eff
    exit $Eff
} finally {
    if ($TmpVenv -and (Test-Path -LiteralPath $TmpVenv)) {
        Remove-Item -LiteralPath $TmpVenv -Recurse -Force -ErrorAction SilentlyContinue
    }
}

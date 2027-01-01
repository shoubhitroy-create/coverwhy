# PowerShell CoverWhy wrapper for non-GitHub CI Windows agents.
# Pinned wheel: coverwhy==0.8.0
# Wheel SHA-256: e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b
# Note: Static-checked only when pwsh is unavailable (Linux sandbox).
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$CwVersion = '0.8.0'
$CwWheelSha256 = 'e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b'
$Provider = if ($env:CW_PROVIDER) { $env:CW_PROVIDER } else { 'local' }
$Engine = if ($env:CW_ENGINE) { $env:CW_ENGINE } else { 'ci' }
$PythonBin = if ($env:COVERWHY_PYTHON) { $env:COVERWHY_PYTHON } else { 'python3' }

$ReportKind = if ($env:CW_REPORT_KIND) { $env:CW_REPORT_KIND } else { 'coverage' }
$BaseReport = if ($env:CW_BASE_REPORT) { $env:CW_BASE_REPORT } else { '' }
$HeadReport = if ($env:CW_HEAD_REPORT) { $env:CW_HEAD_REPORT } else { '' }
$JunitBase = if ($env:CW_JUNIT_BASE) { $env:CW_JUNIT_BASE } else { '' }
$JunitHead = if ($env:CW_JUNIT_HEAD) { $env:CW_JUNIT_HEAD } else { '' }
$BaseManifest = if ($env:CW_BASE_MANIFEST) { $env:CW_BASE_MANIFEST } else { '' }
$HeadManifest = if ($env:CW_HEAD_MANIFEST) { $env:CW_HEAD_MANIFEST } else { '' }
$Format = if ($env:CW_FORMAT) { $env:CW_FORMAT } else { 'auto' }
$Mode = if ($env:CW_MODE) { $env:CW_MODE } else { 'advisory' }
$StrictScope = if ($env:CW_STRICT_SCOPE) { $env:CW_STRICT_SCOPE } else { 'false' }
$NormalizeSeparators = if ($env:CW_NORMALIZE_SEPARATORS) { $env:CW_NORMALIZE_SEPARATORS } else { 'false' }
$MinCoverage = if ($env:CW_MIN_COVERAGE) { $env:CW_MIN_COVERAGE } else { '' }
$MaxDropPp = if ($env:CW_MAX_DROP_PP) { $env:CW_MAX_DROP_PP } else { '' }
$OutDir = if ($env:CW_OUT_DIR) { $env:CW_OUT_DIR } else { 'coverwhy-artifacts' }
$BaselineKind = if ($env:CW_BASELINE_KIND) { $env:CW_BASELINE_KIND } else { 'explicit-user' }
$BaselineRef = if ($env:CW_BASELINE_REF) { $env:CW_BASELINE_REF } else { '' }
$Branch = if ($env:CW_BRANCH) { $env:CW_BRANCH } else { '' }
$ExpectedBranch = if ($env:CW_EXPECTED_BRANCH) { $env:CW_EXPECTED_BRANCH } else { '' }
$JobSkipped = if ($env:CW_JOB_SKIPPED) { $env:CW_JOB_SKIPPED } else { 'false' }

$Utf8NoBom = [System.Text.UTF8Encoding]::new($false)
$Errors = New-Object System.Collections.Generic.List[string]

function Add-CwError([string]$Message) {
    $Errors.Add($Message)
    [Console]::Error.WriteLine("ERROR: $Message")
}

function Get-EffectiveExit([int]$NativeCode, [string]$DiagStatus, $CiCode) {
    if ($NativeCode -ne 0) {
        if ($NativeCode -gt 255 -or $NativeCode -lt 0) { return 1 }
        return $NativeCode
    }
    if ($DiagStatus -in @('invalid_input', 'missing_artifact', 'coverage_error', 'junit_error', 'ci_error', 'skipped_required_job')) {
        return 2
    }
    if ($Mode -eq 'strict' -and $null -ne $CiCode -and $CiCode -ne 0) {
        return 1
    }
    return 0
}

function Write-CwUtf8File([string]$Path, [string]$Content) {
    [System.IO.File]::WriteAllText($Path, $Content, $Utf8NoBom)
}

function Write-CwStatus([string]$DiagStatus, $CiCode, [int]$NativeCode, [int]$EffCode) {
    $Payload = [ordered]@{
        schema = 'coverwhy-provider-status-v1'
        provider = $Provider
        engine = $Engine
        coverwhy_version = $CwVersion
        wheel_sha256 = $CwWheelSha256
        report_kind = $ReportKind
        mode = $Mode
        format = $Format
        native_exit_code = $NativeCode
        ci_exit_code = $CiCode
        diagnostic_status = $DiagStatus
        effective_exit_code = $EffCode
        baseline_kind = $BaselineKind
        baseline_ref = $BaselineRef
        branch = $Branch
        validation_mode = 'local_wrapper'
        hosted_status = 'hosted_unverified'
        errors = @($Errors)
    }
    $Json = ($Payload | ConvertTo-Json -Depth 4) + "`n"
    Write-CwUtf8File (Join-Path $OutDir 'status.json') $Json
}

function Stop-OutputRefused([string]$Reason, [int]$NativeCode) {
    $Eff = Get-EffectiveExit $NativeCode 'invalid_input' $null
    [Console]::Error.WriteLine("CoverWhy output refused: $Reason; use a fresh output directory. Existing artifacts were retained.")
    [Console]::Error.WriteLine("{`"schema`":`"coverwhy-provider-output-refusal-v1`",`"diagnostic_status`":`"output_refused`",`"reason`":`"$Reason`",`"native_exit_code`":$NativeCode,`"effective_exit_code`":$Eff,`"status_json_written`":false}")
    exit $Eff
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

if (-not $OutDir -or -not (Test-SafePath 'out_dir' $OutDir) -or $OutDir.StartsWith('-')) {
    Stop-OutputRefused 'invalid_output_path' $NativeExitCode
}

$FullOutDir = [System.IO.Path]::GetFullPath($OutDir)
if (Test-Path -LiteralPath $FullOutDir) {
    $OutItem = Get-Item -LiteralPath $FullOutDir -Force
    if (($OutItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -or -not $OutItem.PSIsContainer) {
        Stop-OutputRefused 'unsafe_output_path' $NativeExitCode
    }
} else {
    New-Item -ItemType Directory -Path $FullOutDir -Force | Out-Null
}

foreach ($Artifact in @('status.json', 'ci-report.json', 'ci-summary.md', 'coverage.json', 'junit.json')) {
    $Candidate = Join-Path $FullOutDir $Artifact
    if (Test-Path -LiteralPath $Candidate) {
        Stop-OutputRefused 'existing_diagnostic_artifact' $NativeExitCode
    }
}

$ClaimDir = Join-Path $FullOutDir '.coverwhy-output-claimed'
try {
    New-Item -ItemType Directory -Path $ClaimDir -ErrorAction Stop | Out-Null
} catch {
    Stop-OutputRefused 'output_already_claimed' $NativeExitCode
}

$Invalid = $false
$AllowedProviders = @('auto', 'github-actions', 'circleci', 'buildkite', 'gitlab-ci', 'jenkins', 'azure-devops', 'bitbucket-pipelines', 'local')
if ($Provider -notin $AllowedProviders) {
    Add-CwError "unsupported CW_PROVIDER '$Provider': coverwhy-ci only accepts $($AllowedProviders -join '|'); use CW_PROVIDER=local for Woodpecker, Drone, Concourse, or Tekton"
    $Invalid = $true
}
if ($ReportKind -notin @('coverage', 'junit', 'both')) { Add-CwError "invalid report_kind: $ReportKind"; $Invalid = $true }
if ($Mode -notin @('advisory', 'strict')) { Add-CwError "invalid mode: $Mode"; $Invalid = $true }
if ($Format -notin @('auto', 'go', 'coverage-py', 'lcov', 'cobertura', 'jacoco', 'clover')) { Add-CwError "invalid format: $Format"; $Invalid = $true }
if ($StrictScope -notin @('true', 'false')) { Add-CwError "invalid strict_scope: $StrictScope"; $Invalid = $true }
if ($NormalizeSeparators -notin @('true', 'false')) { Add-CwError "invalid normalize_separators: $NormalizeSeparators"; $Invalid = $true }
if ($JobSkipped -notin @('true', 'false')) { Add-CwError "invalid job_skipped: $JobSkipped"; $Invalid = $true }
if ($MinCoverage -ne '' -and $MinCoverage -notmatch '^[0-9]+(\.[0-9]+)?$') { Add-CwError "invalid min_coverage: $MinCoverage"; $Invalid = $true }
if ($MaxDropPp -ne '' -and $MaxDropPp -notmatch '^[0-9]+(\.[0-9]+)?$') { Add-CwError "invalid max_drop_pp: $MaxDropPp"; $Invalid = $true }

if ($Invalid) {
    $Eff = Get-EffectiveExit $NativeExitCode 'invalid_input' $null
    Write-CwStatus 'invalid_input' $null $NativeExitCode $Eff
    exit $Eff
}

if ($JobSkipped -eq 'true') {
    Add-CwError 'upstream required test job was skipped'
    $Eff = Get-EffectiveExit $NativeExitCode 'skipped_required_job' $null
    Write-CwStatus 'skipped_required_job' $null $NativeExitCode $Eff
    exit $Eff
}

$TmpVenv = $null
try {
    $CiArgs = @(
        '--provider', $Provider,
        '--mode', $Mode,
        '--native-exit-code', "$NativeExitCode",
        '--baseline-kind', $BaselineKind,
        '--json-out', (Join-Path $FullOutDir 'ci-report.json'),
        '--summary-out', (Join-Path $FullOutDir 'ci-summary.md')
    )
    if ($BaseReport) { $CiArgs += @('--coverage-base', [System.IO.Path]::GetFullPath($BaseReport)) }
    if ($HeadReport) { $CiArgs += @('--coverage-head', [System.IO.Path]::GetFullPath($HeadReport)) }
    if ($JunitBase) { $CiArgs += @('--junit-base', [System.IO.Path]::GetFullPath($JunitBase)) }
    if ($JunitHead) { $CiArgs += @('--junit-head', [System.IO.Path]::GetFullPath($JunitHead)) }
    if ($BaseManifest) { $CiArgs += @('--base-manifest', [System.IO.Path]::GetFullPath($BaseManifest)) }
    if ($HeadManifest) { $CiArgs += @('--manifest', [System.IO.Path]::GetFullPath($HeadManifest)) }
    if ($StrictScope -eq 'true') { $CiArgs += '--strict-scope' }
    if ($NormalizeSeparators -eq 'true') { $CiArgs += '--normalize-separators' }
    if ($MinCoverage -ne '') { $CiArgs += @('--min-coverage', $MinCoverage) }
    if ($MaxDropPp -ne '') { $CiArgs += @('--max-drop-pp', $MaxDropPp) }
    if ($Branch -ne '') { $CiArgs += @('--branch', $Branch) }
    if ($ExpectedBranch -ne '') { $CiArgs += @('--expected-branch', $ExpectedBranch) }

    $CiStderrPath = Join-Path $FullOutDir 'ci.stderr.txt'
    $CwRepoRoot = $env:COVERWHY_REPO_ROOT
    $CwCiBin = $env:COVERWHY_CI_BIN
    $CiRc = 0
    if ($CwRepoRoot) {
        & $PythonBin (Join-Path $CwRepoRoot 'coverwhy_ci.py') @CiArgs 2> $CiStderrPath
        $CiRc = $LASTEXITCODE
    } elseif ($CwCiBin) {
        & $CwCiBin @CiArgs 2> $CiStderrPath
        $CiRc = $LASTEXITCODE
    } else {
        $TmpVenv = Join-Path ([System.IO.Path]::GetTempPath()) ('coverwhy-' + [System.Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $TmpVenv -Force | Out-Null
        $ReqFile = Join-Path $TmpVenv 'requirements.txt'
        Write-CwUtf8File $ReqFile "coverwhy==$CwVersion --hash=sha256:$CwWheelSha256`n"
        $VenvDir = Join-Path $TmpVenv 'venv'
        & $PythonBin -m venv $VenvDir
        $VenvPy = Join-Path $VenvDir 'Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $VenvPy)) { $VenvPy = Join-Path $VenvDir 'bin/python' }
        & $VenvPy -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r $ReqFile
        $VenvCi = Join-Path $VenvDir 'Scripts\coverwhy-ci.exe'
        if (-not (Test-Path -LiteralPath $VenvCi)) { $VenvCi = Join-Path $VenvDir 'bin/coverwhy-ci' }
        & $VenvCi @CiArgs 2> $CiStderrPath
        $CiRc = $LASTEXITCODE
    }

    $DiagStatus = 'ok'
    if ($CiRc -ge 2) {
        $DiagStatus = 'ci_error'
        $LastLine = ''
        if (Test-Path -LiteralPath $CiStderrPath) {
            $NonEmpty = Get-Content -LiteralPath $CiStderrPath -ErrorAction SilentlyContinue | Where-Object { $_.Trim() -ne '' }
            if ($NonEmpty) { $LastLine = ($NonEmpty | Select-Object -Last 1).Trim() }
        }
        if ($LastLine) {
            Add-CwError "coverwhy-ci exited $CiRc (see ci.stderr.txt): $LastLine"
        } else {
            Add-CwError "coverwhy-ci exited $CiRc (see ci.stderr.txt)"
        }
    } elseif ($CiRc -ne 0) {
        $DiagStatus = 'ci_failed'
    }

    $Eff = Get-EffectiveExit $NativeExitCode $DiagStatus $CiRc
    Write-CwStatus $DiagStatus $CiRc $NativeExitCode $Eff
    exit $Eff
} finally {
    if ($TmpVenv -and (Test-Path -LiteralPath $TmpVenv)) {
        Remove-Item -LiteralPath $TmpVenv -Recurse -Force -ErrorAction SilentlyContinue
    }
}

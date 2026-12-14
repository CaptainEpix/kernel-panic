# Bootstrap without requiring Python to be on PATH.
$argumentsForSetup = $args
$pythonArguments = @('-3')
$pythonExecutable = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($pythonExecutable) {
    & $pythonExecutable.Source -3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>$null
    if ($LASTEXITCODE -ne 0) { $pythonExecutable = $null }
}
if ($pythonExecutable) {
    & $pythonExecutable.Source @pythonArguments "$PSScriptRoot\judge_setup.py" @argumentsForSetup
    exit $LASTEXITCODE
}

$candidates = @(Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
    ForEach-Object { $_.Source })
foreach ($root in @('HKCU:\Software\Python\PythonCore', 'HKLM:\Software\Python\PythonCore')) {
    $candidates += @(Get-ChildItem $root -ErrorAction SilentlyContinue | ForEach-Object {
        $entry = Get-Item (Join-Path $_.PSPath 'InstallPath') -ErrorAction SilentlyContinue
        if ($entry -and $entry.GetValue('')) { Join-Path $entry.GetValue('') 'python.exe' }
    })
}
foreach ($candidate in ($candidates | Select-Object -Unique)) {
    if ($candidate -like '*\Microsoft\WindowsApps\*' -or !(Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
    & $candidate -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>$null
    if ($LASTEXITCODE -eq 0) {
        & $candidate "$PSScriptRoot\judge_setup.py" @argumentsForSetup
        exit $LASTEXITCODE
    }
}
Write-Host 'Python 3.10 or later is required for both launch modes.'
Write-Host 'Install Python 3.12 from https://www.python.org/downloads/windows/ and rerun this launcher.'
if (Get-Command winget.exe -ErrorAction SilentlyContinue) {
    Write-Host 'Optional install from a terminal: winget install --exact --id Python.Python.3.12 --source winget'
}
if ($argumentsForSetup[0] -eq 'menu') { Read-Host 'Press Enter to close' | Out-Null }
exit 2

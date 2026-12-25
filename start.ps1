param([string]$DataDir)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
Set-Location -LiteralPath $PSScriptRoot
$previousDataDir=$env:B1_DATA_DIR
if ($DataDir) {
    $resolved=(Resolve-Path -LiteralPath $DataDir -ErrorAction Stop).Path
    if (-not (Test-Path -LiteralPath (Join-Path $resolved 'inventory.sqlite3') -PathType Leaf)) { throw 'No inventory database found' }
    $env:B1_DATA_DIR=$resolved
}
$b1Python=(Get-Command python).Source
$b1PythonWindowless=Join-Path (Split-Path $b1Python) 'pythonw.exe'
try {
    Start-Process -FilePath $b1PythonWindowless -ArgumentList 'app.py' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
} finally {
    $env:B1_DATA_DIR=$previousDataDir
}

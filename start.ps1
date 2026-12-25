[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
Set-Location -LiteralPath $PSScriptRoot
$b1Python=(Get-Command python).Source
$b1PythonWindowless=Join-Path (Split-Path $b1Python) 'pythonw.exe'
Start-Process -FilePath $b1PythonWindowless -ArgumentList 'app.py' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden

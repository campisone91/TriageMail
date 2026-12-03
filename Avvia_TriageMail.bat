@echo off
setlocal
cd /d "%~dp0"

REM 1. Se l'eseguibile desktop nativo e' gia' presente, avvialo direttamente (gestisce da solo anche il primo avvio)
if exist "%~dp0TriageMail.exe" (
    start "" "%~dp0TriageMail.exe" %*
    exit /b 0
)

REM 2. Se l'ambiente virtuale .venv esiste gia', avvia tramite pythonw
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py" %*
    exit /b 0
)

REM 3. Primo avvio senza .venv ne' TriageMail.exe: cerca Python di sistema per aprire l'Installazione Guidata
where py >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    py -3 "%~dp0app.py" --setup %*
    exit /b %ERRORLEVEL%
)

where python >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    python "%~dp0app.py" --setup %*
    exit /b %ERRORLEVEL%
)

REM 4. Se nemmeno Python e' installato sul PC, proponi l'installazione guidata automatica di Python 3.12 via winget
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Add-Type -AssemblyName System.Windows.Forms; " ^
  "$ans = [System.Windows.Forms.MessageBox]::Show('Python 3 non risulta ancora installato su questo PC.`n`nVuoi installare automaticamente Python 3.12 e avviare la configurazione guidata di TriageMail?', 'TriageMail - Primo Avvio', 'YesNo', 'Question'); " ^
  "if ($ans -eq 'Yes') { winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements }"

where py >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    py -3 "%~dp0app.py" --setup %*
    exit /b %ERRORLEVEL%
)

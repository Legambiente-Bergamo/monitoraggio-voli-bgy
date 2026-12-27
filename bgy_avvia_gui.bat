@echo off
REM bgy_avvia_gui.bat - Avvia la GUI della BGY Monitoring Suite
REM Versione 1.0.0 - 27/12/2026 - Cantiere GUI (sostituisce Avvia BGY.bat)
REM
REM Nessuna auto-elevazione UAC: gira con i privilegi dell'utente.
REM Percorsi relativi alla cartella di questo file.
REM Non scrive log: il logging resta alla GUI.
REM La GUI gira in primo piano, come in Avvia BGY.bat: la finestra resta
REM aperta finche la GUI e aperta. Codice di uscita = codice della GUI.
REM In caso di errore il messaggio resta visibile fino alla pressione di un tasto.

setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo ERRORE: .venv\Scripts\python.exe non trovato.
    echo La cartella .venv deve trovarsi accanto a questo file.
    echo.
    pause
    exit /b 2
)

".venv\Scripts\python.exe" --version >nul 2>&1
if errorlevel 1 (
    echo ERRORE: il Python della .venv non si avvia.
    echo Probabile Python di base mancante: ricreare la .venv.
    echo.
    pause
    exit /b 2
)

".venv\Scripts\python.exe" bgy_gui.py
set "BGY_RC=%errorlevel%"
if not "%BGY_RC%"=="0" (
    echo.
    echo La GUI si e chiusa con codice %BGY_RC%.
    echo.
    pause
)
endlocal & exit /b %BGY_RC%

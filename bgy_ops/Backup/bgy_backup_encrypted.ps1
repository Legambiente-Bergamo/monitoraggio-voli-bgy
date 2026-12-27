<#
.SYNOPSIS
    Backup cifrato giornaliero dei file sensibili della BGY Monitoring Suite.

.DESCRIPTION
    Crea due archivi .7z e li carica su Google Drive (gdrive:BGY_Backup_Encrypted/):

      1) bgy_config_YYYY-MM-DD.7z  (CIFRATO AES-256, header cifrato)
         Contenuto: bgy_config/*.json + bgy_docs/tasks_windows/*.xml

      2) bgy_suite_YYYY-MM-DD.7z   (NON cifrato)
         Contenuto: codice + script + docs + config pubblica
         Esclude: bgy_config/*.json (credenziali), bgy_data/, .git/
         Esclude: file di backup (*.bak, *.bak_*, *.CORROTTO_*, *.patched,
                  *.avionio_ok, *.criterio_b_v2_ok, *.cross_source_ok, *.bak_tmp)

    Retention: elimina da Drive i file piu' vecchi di 7 giorni.

    Eseguito dal task di sistema BGY_BackupEncrypted (LogonType=S4U).

.VERSION
    v1.0.4 (P1 ripristino post-ransomware, 21/12/2026):
        - rclone cercato automaticamente (parametro -RclonePath, PATH, WinGet, Program Files)
        - file password da %USERPROFILE%\.bgy_backup_pwd (parametro -PasswordFile)
        - 7-Zip da %ProgramFiles%; requirements-lock.txt nell'archivio suite
        - mail di allarme con il Python della .venv (motivo passato in variabile d'ambiente)

    v1.0.3 (SEC-04-bis, 26/11/2026):
        - NEW: pre-check rclone prima della creazione degli archivi.
          Esegue 'rclone lsd gdrive: --max-depth 1'; se fallisce (Drive non
          raggiungibile o token scaduto) invia Send-BackupAlert e interrompe.
        - NEW: la cartella bgy_tests e' inclusa nell'archivio suite.

    v1.0.2 (SEC-04-bis, 11/11/2026):
        - FIX: rimosso "bgy_supervisor.ps1" dalla lista root. Il file e' stato
          spostato in bgy_ops/bgy_supervisor.ps1 (Addendum 15) ed e' gia'
          incluso nella cartella bgy_ops. 7z dava WARNING (exit code 1)
          perche' non lo trovava, e lo script falliva inutilmente.
        - FIX: exit code 1 (warning) non e' piu' trattato come errore fatale.
          7z restituisce 1 quando salta un file ma crea comunque l'archivio.
          Ora lo script logga il warning e continua. Fallisce solo su exit code 2+.
        - Aggiunta esclusione file di backup (*.bak, *.bak_*, *.CORROTTO_*,
          *.patched, *.avionio_ok, *.criterio_b_v2_ok, *.cross_source_ok, *.bak_tmp).

    v1.0.1 (SEC-04, 14/10/2026):
        - FIX CRITICO: variabile $pwd -> $secret.
    v1.0.0 (SEC-04, 13/10/2026) - prima versione (con bug $pwd).

.NOTES
    Password: letta da %USERPROFILE%\.bgy_backup_pwd (o parametro -PasswordFile)
    Log:      bgy_data/bgy_logs/backup_encrypted.log
#>

[CmdletBinding()]
param(
    [string]$RclonePath = '',
    [string]$PasswordFile = ''
)

$ErrorActionPreference = "Stop"

# =============================================================================
# CONFIGURAZIONE
# =============================================================================
$ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
function Find-Rclone([string]$Esplicito) {
    # P1 21/12/2026: parametro, PATH, WinGet (Links e Packages), Program Files
    if ($Esplicito) {
        if (Test-Path -LiteralPath $Esplicito -PathType Leaf) { return $Esplicito }
        return ''
    }
    $gc = Get-Command rclone.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($gc) { return $gc.Source }
    $cand = New-Object System.Collections.Generic.List[string]
    if ($env:LOCALAPPDATA) { $cand.Add((Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\rclone.exe")) }
    if ($env:ProgramFiles) { $cand.Add((Join-Path $env:ProgramFiles "rclone\rclone.exe")) }
    foreach ($c in $cand) { if (Test-Path -LiteralPath $c -PathType Leaf) { return $c } }
    if ($env:LOCALAPPDATA) {
        $pkg = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages"
        if (Test-Path -LiteralPath $pkg) {
            $f = Get-ChildItem -LiteralPath $pkg -Filter "rclone.exe" -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($f) { return $f.FullName }
        }
    }
    return ''
}

$SevenZip         = Join-Path $env:ProgramFiles "7-Zip\7z.exe"
$Rclone           = Find-Rclone $RclonePath
if ($PasswordFile) { $PwdFile = $PasswordFile } else { $PwdFile = Join-Path $env:USERPROFILE ".bgy_backup_pwd" }
$GDriveFolder     = "gdrive:BGY_Backup_Encrypted"
$RetentionDays    = 7

$LogDir           = Join-Path $ProjectRoot "bgy_data\bgy_logs"
$LogFile          = Join-Path $LogDir "backup_encrypted.log"
$TmpDir           = Join-Path $ProjectRoot "bgy_data\bgy_backup_encrypted_tmp"

# =============================================================================
# UTILITY
# =============================================================================

function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $line = "[$ts] [$Level] $Message"
    Write-Host $line
    if (!(Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
}

function Send-BackupAlert {
    param([string]$Reason)
    try {
        $py = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $py)) { throw "Python della .venv non trovato: $py" }
        $env:BGY_ALERT_REASON = [string]$Reason
        $cmd = "import os; from bgy_core.bgy_mailer import send_backup_alert; send_backup_alert(os.environ.get('BGY_ALERT_REASON', ''))"
        Push-Location $ProjectRoot
        & $py -c $cmd 2>&1 | Out-Null
        Pop-Location
        Remove-Item Env:BGY_ALERT_REASON -ErrorAction SilentlyContinue
    } catch {
        Write-Log "Impossibile inviare email di allarme: $_" "WARN"
    }
}

# =============================================================================
# START
# =============================================================================

Write-Log "===== AVVIO BACKUP CIFRATO (v1.0.4) ====="
$exitCode = 0
$dateStr = Get-Date -Format "yyyy-MM-dd"

try {

    # -------------------------------------------------------------------------
    # 1) Verifica prerequisiti
    # -------------------------------------------------------------------------
    Write-Log "Verifica prerequisiti..."

    if (!(Test-Path $SevenZip)) {
        throw "7-Zip non trovato in $SevenZip"
    }
    if (-not $Rclone) {
        throw "rclone non trovato (parametro -RclonePath, PATH, WinGet, Program Files)"
    }
    if (!(Test-Path $PwdFile)) {
        throw "File password non trovato: $PwdFile"
    }
    if (!(Test-Path $ProjectRoot)) {
        throw "Project root non trovata: $ProjectRoot"
    }

    # Leggi password (mai loggata)
    $secret = (Get-Content $PwdFile -Raw).Trim()
    if ([string]::IsNullOrWhiteSpace($secret)) {
        throw "File password vuoto: $PwdFile"
    }
    Write-Log "Password letta da $PwdFile (lunghezza: $($secret.Length) caratteri)"

    # Crea cartella temporanea
    if (Test-Path $TmpDir) { Remove-Item $TmpDir -Recurse -Force }
    New-Item -ItemType Directory -Path $TmpDir -Force | Out-Null

    # Pre-check rclone (v1.0.3): verifica connessione a Drive prima di creare gli archivi
    Write-Log "Pre-check rclone: verifica connessione a Drive..."
    & $Rclone lsd gdrive: --max-depth 1 --log-level ERROR 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Send-BackupAlert "Pre-check rclone fallito (exit $LASTEXITCODE): Drive non raggiungibile o token scaduto"
        throw "Pre-check rclone fallito (exit $LASTEXITCODE)"
    }
    Write-Log "Pre-check rclone: OK"

    # -------------------------------------------------------------------------
    # 2) Archivio 1 - CIFRATO (credenziali + XML task)
    # -------------------------------------------------------------------------
    $archiveConfig = Join-Path $TmpDir "bgy_config_$dateStr.7z"
    Write-Log "Creazione archivio cifrato: $archiveConfig"

    Push-Location $ProjectRoot
    try {
        & $SevenZip a -t7z -mx=7 `
            "-p$secret" -mhe=on `
            $archiveConfig `
            "bgy_config\*.json" `
            "bgy_docs\tasks_windows\*.xml" `
            | Out-Null
        $exit1 = $LASTEXITCODE
        if ($exit1 -ge 2) {
            throw "7z (config) exit code: $exit1"
        } elseif ($exit1 -eq 1) {
            Write-Log "7z (config) ha restituito warning (exit 1). Archivio comunque creato." "WARN"
        }
    } finally {
        Pop-Location
    }

    if (!(Test-Path $archiveConfig)) {
        throw "Archivio config non creato"
    }
    $sizeConfig = [math]::Round((Get-Item $archiveConfig).Length / 1KB, 1)
    Write-Log "Archivio config creato: $sizeConfig KB"

    # -------------------------------------------------------------------------
    # 3) Archivio 2 - NON cifrato (codice + suite)
    # -------------------------------------------------------------------------
    $archiveSuite = Join-Path $TmpDir "bgy_suite_$dateStr.7z"
    Write-Log "Creazione archivio suite: $archiveSuite"

    Push-Location $ProjectRoot
    try {
        & $SevenZip a -t7z -mx=5 `
            $archiveSuite `
            "bgy_core" "bgy_scanners" "bgy_reports" "bgy_exporters" `
            "bgy_gui" "bgy_utils" "bgy_tools" "bgy_ops" `
            "bgy_docs" "bgy_tests" `
            "bgy_config\config_data.json" `
            "bgy_scheduler.py" "bgy_watchdog.py" "bgy_gui.py" `
            "bgy_avvia_headless.bat" "bgy_avvia_gui.bat" `
            "requirements.txt" "requirements-lock.txt" `
            -xr!"__pycache__" -xr!"*.pyc" -xr!".pytest_cache" -xr!".mypy_cache" `
            -xr!"*.bak" -xr!"*.bak_*" -xr!"*.CORROTTO_*" `
            -xr!"*.patched" -xr!"*.avionio_ok" -xr!"*.criterio_b_v2_ok" `
            -xr!"*.cross_source_ok" -xr!"*.bak_tmp" `
            | Out-Null
        $exit2 = $LASTEXITCODE
        if ($exit2 -ge 2) {
            throw "7z (suite) exit code: $exit2"
        } elseif ($exit2 -eq 1) {
            Write-Log "7z (suite) ha restituito warning (exit 1). Archivio comunque creato." "WARN"
        }
    } finally {
        Pop-Location
    }

    if (!(Test-Path $archiveSuite)) {
        throw "Archivio suite non creato"
    }
    $sizeSuite = [math]::Round((Get-Item $archiveSuite).Length / 1KB, 1)
    Write-Log "Archivio suite creato: $sizeSuite KB"

    # -------------------------------------------------------------------------
    # 4) Assicura esistenza cartella remota
    # -------------------------------------------------------------------------
    Write-Log "Verifica cartella remota: $GDriveFolder"
    & $Rclone mkdir $GDriveFolder --log-level ERROR
    if ($LASTEXITCODE -ne 0) {
        throw "rclone mkdir exit code: $LASTEXITCODE"
    }

    # -------------------------------------------------------------------------
    # 5) Upload su Google Drive
    # -------------------------------------------------------------------------
    Write-Log "Upload archivio config su Drive..."
    & $Rclone copy $archiveConfig "$GDriveFolder/" --log-level ERROR
    if ($LASTEXITCODE -ne 0) {
        throw "rclone upload (config) exit code: $LASTEXITCODE"
    }

    Write-Log "Upload archivio suite su Drive..."
    & $Rclone copy $archiveSuite "$GDriveFolder/" --log-level ERROR
    if ($LASTEXITCODE -ne 0) {
        throw "rclone upload (suite) exit code: $LASTEXITCODE"
    }

    Write-Log "Upload completato"

    # -------------------------------------------------------------------------
    # 6) Retention: elimina file >7 giorni
    # -------------------------------------------------------------------------
    Write-Log "Retention: elimino file >$RetentionDays giorni"
    & $Rclone delete $GDriveFolder --min-age "${RetentionDays}d" --log-level ERROR
    if ($LASTEXITCODE -ne 0) {
        Write-Log "rclone delete exit code: $LASTEXITCODE (non bloccante)" "WARN"
    }

    # -------------------------------------------------------------------------
    # 7) Cleanup temporanei
    # -------------------------------------------------------------------------
    Write-Log "Cleanup cartella temporanea"
    Remove-Item $TmpDir -Recurse -Force -ErrorAction SilentlyContinue

    Write-Log "===== BACKUP CIFRATO COMPLETATO ====="

} catch {
    $exitCode = 1
    Write-Log "ERRORE: $_" "ERROR"
    Write-Log $_.ScriptStackTrace "ERROR"
    Send-BackupAlert "Backup cifrato fallito: $_"
    Write-Log "===== BACKUP CIFRATO FALLITO ====="
} finally {
    if (Test-Path $TmpDir) {
        Remove-Item $TmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

exit $exitCode
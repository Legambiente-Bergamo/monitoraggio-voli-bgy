# bgy_backup_db.ps1
# P1 21/12/2026: rclone cercato automaticamente (PATH, WinGet, Program Files); mail con il Python della .venv
# Esegue il dump di PostgreSQL, verifica l'integrita, applica la retention
# locale e remota, carica su Google Drive tramite rclone.
# In caso di errore, invia una notifica email immediata.
$ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$BackupDir    = Join-Path $ProjectRoot "bgy_data\bgy_db_backup"
$LogFile      = Join-Path $ProjectRoot "bgy_data\bgy_logs\backup.log"
$PgDump       = "C:\Program Files\PostgreSQL\17\bin\pg_dump.exe"
$PgRestore    = "C:\Program Files\PostgreSQL\17\bin\pg_restore.exe"
$RcloneRemote = "gdrive:BGY_Backup"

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

$Rclone = Find-Rclone ''

$DbUser = "bgy_user"
$DbName = "bgy_monitoring"
$DbHost = "localhost"

$RetentionDays = 30

function Write-Log($msg) {
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    "$timestamp - $msg" | Out-File -FilePath $LogFile -Append -Encoding UTF8
}

function Send-FailureAlert($reason) {
    # Chiama il mailer Python per inviare l'email di allarme
    try {
        $py = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $py)) { throw "Python della .venv non trovato: $py" }
        $env:BGY_ALERT_REASON = [string]$reason
        $pyArgs = @("-c", "import os; from bgy_core.bgy_mailer import send_backup_alert; send_backup_alert(os.environ.get('BGY_ALERT_REASON', ''))")
        Set-Location $ProjectRoot
        & $py $pyArgs 2>&1 | Out-Null
        Remove-Item Env:BGY_ALERT_REASON -ErrorAction SilentlyContinue
        Write-Log "Email di allarme inviata."
    } catch {
        Write-Log "Impossibile inviare email di allarme: $_"
    }
}

# Crea cartella backup se non esiste
if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
}

$dateStr = Get-Date -Format "yyyy-MM-dd_HHmm"
$dumpFile = Join-Path $BackupDir "bgy_monitoring_$dateStr.dump"

# 1. pg_dump
Write-Log "Avvio backup DB: $dumpFile"
try {
    & $PgDump -U $DbUser -h $DbHost -d $DbName -F c -f $dumpFile 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump ha restituito codice $LASTEXITCODE"
    }
    Write-Log "pg_dump completato."
} catch {
    $reason = "pg_dump fallito: $_"
    Write-Log "ERRORE: $reason"
    Send-FailureAlert $reason
    exit 1
}

# 2. Verifica integritÃ 
try {
    $verify = & $PgRestore -l $dumpFile 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "pg_restore -l ha restituito codice $LASTEXITCODE"
    }
    Write-Log "Verifica integritÃ  OK."
} catch {
    $reason = "Verifica integritÃ  fallita: $_"
    Write-Log "ERRORE: $reason"
    Send-FailureAlert $reason
    exit 1
}

# 3. Retention locale
$cutoff = (Get-Date).AddDays(-$RetentionDays)
$oldFiles = Get-ChildItem -Path $BackupDir -Filter "bgy_monitoring_*.dump" |
    Where-Object { $_.LastWriteTime -lt $cutoff }
foreach ($f in $oldFiles) {
    Remove-Item $f.FullName -Force
    Write-Log "Rimosso dump locale vecchio: $($f.Name)"
}

# 4. Upload su Google Drive
Write-Log "Upload su Google Drive: $RcloneRemote"
try {
    if (-not $Rclone) { throw "rclone non trovato (PATH, WinGet, Program Files)" }
    & $Rclone copy $dumpFile $RcloneRemote --log-file $LogFile --log-level INFO 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "rclone copy ha restituito codice $LASTEXITCODE"
    }
    Write-Log "Upload completato."
} catch {
    $reason = "Upload rclone fallito: $_"
    Write-Log "ERRORE: $reason"
    Send-FailureAlert $reason
    exit 1
}

# 5. Retention remota
Write-Log "Retention remota su Google Drive..."
try {
    & $Rclone delete $RcloneRemote --min-age "${RetentionDays}d" --log-file $LogFile --log-level INFO 2>&1 | Out-Null
    Write-Log "Retention remota completata."
} catch {
    Write-Log "ATTENZIONE: retention remota fallita: $_"
    # Non blocca: il backup locale Ã¨ OK, il file remoto Ã¨ stato caricato.
}

Write-Log "Backup completato con successo."
exit 0
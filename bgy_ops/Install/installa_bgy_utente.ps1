<#
installa_bgy_utente.ps1 - Installazione della BGY Monitoring Suite, parte account standard
Versione 1.0.0 - W6, 23/12/2026

Uso (PowerShell 5.1 NORMALE, non come amministratore, dall'account standard):
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installa_bgy_utente.ps1 [-SoloVerifica]

Da eseguire DOPO installa_bgy_admin.ps1.

Cosa fa:
  1. controlla: account non amministratore, .venv utilizzabile, scrittura nei log,
     config_database.json, config_mail.json, password dei backup, rclone, task registrati;
  2. installa il browser Chromium di Playwright nel profilo dell'account, se manca;
  3. crea %APPDATA%\postgresql\pgpass.conf, se manca, leggibile solo da questo account,
     con la password letta da config_database.json (mai mostrata);
  4. verifica la connessione al database senza password interattiva (psql -w);
  5. stampa il riepilogo OK / AVVISO / AZIONE / KO.
Non configura rclone (passo manuale) e non avvia lo scheduler.
Con -SoloVerifica esegue solo i controlli: l'unica scrittura e un file di prova
nella cartella dei log, cancellato subito.
#>
param(
    [switch]$SoloVerifica
)

$ErrorActionPreference = 'Continue'
$bgyRoot      = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$esitiList    = New-Object System.Collections.Generic.List[object]
$plainEnc     = New-Object System.Text.UTF8Encoding($false)
$venvPy       = Join-Path $bgyRoot '.venv\Scripts\python.exe'
$cfgDbPath    = Join-Path $bgyRoot 'bgy_config\config_database.json'
$cfgMailPath  = Join-Path $bgyRoot 'bgy_config\config_mail.json'
$logDir       = Join-Path $bgyRoot 'bgy_data\bgy_logs'
$psqlExe      = Join-Path $env:ProgramFiles 'PostgreSQL\17\bin\psql.exe'
$pgpassDir    = Join-Path $env:APPDATA 'postgresql'
$pgpassFile   = Join-Path $pgpassDir 'pgpass.conf'
$pwBackupFile = Join-Path $env:USERPROFILE '.bgy_backup_pwd'
$rcloneConf   = Join-Path $env:APPDATA 'rclone\rclone.conf'
$pwBrowserDir = Join-Path $env:LOCALAPPDATA 'ms-playwright'
$impCode      = "import psycopg, playwright, pandas, matplotlib; print('IMPORT_OK')"

function Add-Esito {
    param([string]$Voce, [string]$Stato, [string]$Dettaglio)
    $esitiList.Add([pscustomobject]@{ Voce = $Voce; Stato = $Stato; Dettaglio = $Dettaglio })
    $rigaE = '[{0}] {1}: {2}' -f $Stato, $Voce, $Dettaglio
    Write-Host $rigaE
}

function Get-KoCount {
    return @($esitiList | Where-Object { $_.Stato -ceq 'KO' }).Count
}

function Test-Chromium {
    if (-not (Test-Path -LiteralPath $pwBrowserDir -PathType Container)) { return $false }
    return (@(Get-ChildItem -LiteralPath $pwBrowserDir -Directory -Filter 'chromium-*' -ErrorAction SilentlyContinue).Count -gt 0)
}

function Test-ConnessioneDb {
    param([string]$HostDb, [string]$PortDb, [string]$UserDb, [string]$NameDb)
    $salvaPw = $env:PGPASSWORD
    $env:PGPASSWORD = $null
    $codPsql = -1
    $outPsql = ''
    try {
        $outPsql = [string](& $psqlExe -h $HostDb -p $PortDb -U $UserDb -d $NameDb -w -t -A -c 'select 1' 2>$null)
        $codPsql = $LASTEXITCODE
    } finally {
        $env:PGPASSWORD = $salvaPw
    }
    return (($codPsql -eq 0) -and ($outPsql.Trim() -ceq '1'))
}

$modoTxt = if ($SoloVerifica) { 'SOLO VERIFICA (nessuna modifica)' } else { 'INSTALLAZIONE' }
$hdrTxt = '=== installa_bgy_utente.ps1 v1.0.0 - {0} ===' -f $modoTxt
Write-Host $hdrTxt
$rigaRoot = 'Radice del progetto: {0}' -f $bgyRoot
Write-Host $rigaRoot
Write-Host '--- Fase 1: controlli ---'

# 1. Account
$idCorr = [Security.Principal.WindowsIdentity]::GetCurrent()
$sidCorr = $idCorr.User.Value
$isAdminGroup = $null
try {
    $ammList = @(Get-LocalGroupMember -SID 'S-1-5-32-544' -ErrorAction Stop | Where-Object { $_.SID.Value -ceq $sidCorr })
    $isAdminGroup = ($ammList.Count -gt 0)
} catch {
    $isAdminGroup = $null
}
if ($null -eq $isAdminGroup) { Add-Esito 'Account' 'AVVISO' ('appartenenza agli amministratori non verificabile: ' + $idCorr.Name) }
elseif (-not $isAdminGroup) { Add-Esito 'Account' 'OK' ('standard: ' + $idCorr.Name) }
elseif ($SoloVerifica) { Add-Esito 'Account' 'AVVISO' ('amministratore (' + $idCorr.Name + '): sul PC definitivo usare l''account standard') }
else { Add-Esito 'Account' 'KO' 'eseguire dall''account standard, non dall''amministratore' }

# 2. .venv
if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
    Add-Esito '.venv' 'KO' 'assente: eseguire prima installa_bgy_admin.ps1'
} else {
    $impOut = [string](& $venvPy -B -c $impCode 2>$null)
    if ($impOut -cmatch 'IMPORT_OK') { Add-Esito '.venv' 'OK' 'utilizzabile da questo account, pacchetti importabili' }
    else { Add-Esito '.venv' 'KO' 'pacchetti non importabili da questo account' }
}

# 3. Scrittura nei log
$provaPath = Join-Path $logDir ('prova_scrittura_' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff') + '.tmp')
try {
    if (-not (Test-Path -LiteralPath $logDir -PathType Container)) { New-Item -ItemType Directory -Path $logDir -ErrorAction Stop | Out-Null }
    [System.IO.File]::WriteAllText($provaPath, 'prova', $plainEnc)
    Remove-Item -LiteralPath $provaPath -Force -ErrorAction Stop
    Add-Esito 'Scrittura nei log' 'OK' $logDir
} catch {
    Add-Esito 'Scrittura nei log' 'KO' 'impossibile scrivere: verificare i permessi concessi da installa_bgy_admin.ps1'
}

# 4. config_database.json (password mai mostrata)
$dbOk = $false
$dbObj = $null
$dbHostV = ''; $dbPortV = ''; $dbNameV = ''; $dbUserV = ''
if (Test-Path -LiteralPath $cfgDbPath -PathType Leaf) {
    try {
        $dbObj = ([System.IO.File]::ReadAllText($cfgDbPath, $plainEnc).TrimStart([char]0xFEFF)) | ConvertFrom-Json
        $dbHostV = [string]$dbObj.host
        $dbPortV = [string]$dbObj.port
        $dbNameV = [string]$dbObj.dbname
        $dbUserV = [string]$dbObj.user
        $haPw = -not [string]::IsNullOrEmpty([string]$dbObj.password)
        if (($dbHostV -ne '') -and ($dbPortV -ne '') -and ($dbNameV -ne '') -and ($dbUserV -ne '') -and $haPw) {
            $dettDb = '{0}:{1} db={2} utente={3}, password presente (non mostrata)' -f $dbHostV, $dbPortV, $dbNameV, $dbUserV
            Add-Esito 'config_database.json' 'OK' $dettDb
            $dbOk = $true
        } else {
            Add-Esito 'config_database.json' 'KO' 'mancano host, port, dbname, user o password'
        }
    } catch {
        Add-Esito 'config_database.json' 'KO' 'JSON non leggibile'
    }
} else {
    Add-Esito 'config_database.json' 'KO' 'assente: va estratto dal pacchetto cifrato (P2)'
}

# 5. config_mail.json
if (Test-Path -LiteralPath $cfgMailPath -PathType Leaf) { Add-Esito 'config_mail.json' 'OK' 'presente' }
else { Add-Esito 'config_mail.json' 'AVVISO' 'assente: nessuna mail partira, allarmi compresi' }

# 6. Password dei backup cifrati
if (Test-Path -LiteralPath $pwBackupFile -PathType Leaf) { Add-Esito 'Password dei backup' 'OK' 'presente (contenuto non letto)' }
else { Add-Esito 'Password dei backup' 'AVVISO' ('assente: ' + $pwBackupFile + ' (dal pacchetto P2); senza, il backup cifrato fallisce') }

# 7. rclone
$rcExe = ''
$rcCmd = Get-Command rclone -ErrorAction SilentlyContinue
if ($rcCmd) { $rcExe = $rcCmd.Source }
if ($rcExe -eq '') {
    $candRcList = @((Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\rclone.exe'), (Join-Path $env:ProgramFiles 'rclone\rclone.exe'))
    foreach ($candRc in $candRcList) {
        if (Test-Path -LiteralPath $candRc -PathType Leaf) { $rcExe = $candRc; break }
    }
}
if ($rcExe -eq '') {
    $wgPkg = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    if (Test-Path -LiteralPath $wgPkg -PathType Container) {
        $trovRc = Get-ChildItem -LiteralPath $wgPkg -Recurse -File -Filter 'rclone.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($trovRc) { $rcExe = $trovRc.FullName }
    }
}
if ($rcExe -eq '') {
    Add-Esito 'rclone' 'AVVISO' 'non trovato da questo account: il backup su Drive fallira'
} elseif (-not (Test-Path -LiteralPath $rcloneConf -PathType Leaf)) {
    Add-Esito 'rclone' 'AVVISO' ('trovato (' + $rcExe + ') ma non configurato: rclone config, remote gdrive, ambito drive.file')
} else {
    & $rcExe lsd 'gdrive:' --contimeout 15s --timeout 30s 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { Add-Esito 'rclone' 'OK' 'collegamento a gdrive: valido' }
    else { Add-Esito 'rclone' 'AVVISO' 'collegamento non valido o scaduto: rclone config reconnect gdrive:' }
}

# 8. Task registrati
$taskBgy = @(Get-ScheduledTask -TaskName 'BGY_*' -ErrorAction SilentlyContinue)
if ($taskBgy.Count -ge 3) { Add-Esito 'Task BGY_*' 'OK' (($taskBgy | ForEach-Object { $_.TaskName }) -join ', ') }
else { Add-Esito 'Task BGY_*' 'AVVISO' ('trovati ' + $taskBgy.Count + ': eseguire installa_bgy_admin.ps1') }

# 9. Chromium di Playwright
if (Test-Chromium) { Add-Esito 'Chromium di Playwright' 'OK' $pwBrowserDir }
else { Add-Esito 'Chromium di Playwright' 'AZIONE' 'da installare nel profilo di questo account' }

# 10. pgpass.conf (contenuto mai mostrato)
$pgpassNuovo = $false
if (Test-Path -LiteralPath $pgpassFile -PathType Leaf) {
    if ($dbOk) {
        $testoPp = [System.IO.File]::ReadAllText($pgpassFile, $plainEnc)
        $patPp = '(?m)^[^#\r\n]*:' + [regex]::Escape($dbNameV) + ':' + [regex]::Escape($dbUserV) + ':'
        $haRiga = $testoPp -match $patPp
        $testoPp = $null
        if ($haRiga) { Add-Esito 'pgpass.conf' 'OK' 'presente con la riga del database (non modificato)' }
        else { Add-Esito 'pgpass.conf' 'AVVISO' 'presente ma senza la riga del database: verificare a mano' }
    } else {
        Add-Esito 'pgpass.conf' 'AVVISO' 'presente, non verificabile senza config_database.json'
    }
} else {
    $pgpassNuovo = $true
    Add-Esito 'pgpass.conf' 'AZIONE' ('da creare: ' + $pgpassFile)
}

# 11. Connessione al database senza password interattiva
if (-not (Test-Path -LiteralPath $psqlExe -PathType Leaf)) {
    Add-Esito 'Connessione al database' 'AVVISO' ('psql non trovato: ' + $psqlExe)
} elseif ($dbOk -and (-not $pgpassNuovo)) {
    if (Test-ConnessioneDb -HostDb $dbHostV -PortDb $dbPortV -UserDb $dbUserV -NameDb $dbNameV) { Add-Esito 'Connessione al database' 'OK' 'riuscita con pgpass.conf' }
    else { Add-Esito 'Connessione al database' 'KO' 'non riuscita con pgpass.conf' }
} else {
    Add-Esito 'Connessione al database' 'AZIONE' 'da verificare dopo la creazione di pgpass.conf'
}

# Fase 2: installazione
$nKo = Get-KoCount
if ($SoloVerifica) {
    Write-Host '--- Fase 2: saltata (SoloVerifica) ---'
} elseif ($nKo -gt 0) {
    Write-Host '--- Fase 2: saltata, ci sono controlli KO. Nessuna modifica eseguita. ---'
} else {
    Write-Host '--- Fase 2: installazione ---'
    $faseOk = $true
    if (-not (Test-Chromium)) {
        & $venvPy -m playwright install chromium
        $codPwInst = $LASTEXITCODE
        if (($codPwInst -eq 0) -and (Test-Chromium)) { Add-Esito 'Installazione Chromium' 'OK' $pwBrowserDir }
        else { Add-Esito 'Installazione Chromium' 'KO' ('codice ' + $codPwInst); $faseOk = $false }
    }
    if ($faseOk -and $pgpassNuovo) {
        $rigaPp = $null
        $pwEsc = $null
        try {
            New-Item -ItemType Directory -Path $pgpassDir -Force | Out-Null
            $pwEsc = ([string]$dbObj.password).Replace('\', '\\').Replace(':', '\:')
            $rigaPp = '*:*:{0}:{1}:{2}' -f $dbNameV, $dbUserV, $pwEsc
            [System.IO.File]::WriteAllText($pgpassFile, ($rigaPp + "`n"), $plainEnc)
            $rigaPp = $null
            $pwEsc = $null
            $grantPp = '{0}:F' -f $env:USERNAME
            & icacls.exe $pgpassFile /inheritance:r /grant:r $grantPp | Out-Null
            $codIca = $LASTEXITCODE
            if ($codIca -ne 0) { throw ('icacls codice ' + $codIca) }
            $nRegole = @((Get-Acl -LiteralPath $pgpassFile).Access).Count
            $dettPp = 'creato, leggibile solo da {0} (regole di accesso: {1})' -f $env:USERNAME, $nRegole
            Add-Esito 'Creazione pgpass.conf' 'OK' $dettPp
        } catch {
            $rigaPp = $null
            $pwEsc = $null
            if (Test-Path -LiteralPath $pgpassFile) { Remove-Item -LiteralPath $pgpassFile -Force -ErrorAction SilentlyContinue }
            Add-Esito 'Creazione pgpass.conf' 'KO' ('non riuscita, file rimosso: ' + $_.Exception.Message)
            $faseOk = $false
        }
        if ($faseOk -and (Test-Path -LiteralPath $psqlExe -PathType Leaf)) {
            if (Test-ConnessioneDb -HostDb $dbHostV -PortDb $dbPortV -UserDb $dbUserV -NameDb $dbNameV) { Add-Esito 'Connessione al database' 'OK' 'riuscita con pgpass.conf' }
            else { Add-Esito 'Connessione al database' 'KO' 'non riuscita: controllare la password in config_database.json' }
        }
    }
}
$dbObj = $null

# Riepilogo
Write-Host '--- Riepilogo ---'
foreach ($statoR in @('OK', 'AVVISO', 'AZIONE', 'KO')) {
    $nR = @($esitiList | Where-Object { $_.Stato -ceq $statoR }).Count
    $rigaR = '  {0}: {1}' -f $statoR, $nR
    Write-Host $rigaR
}
Write-Host 'Promemoria: con l''app Google in stato Test il collegamento rclone scade ogni 7 giorni (rclone config reconnect gdrive:).'
$nKoFin = Get-KoCount
if ($nKoFin -gt 0) {
    Write-Host 'Esito: KO. Correggere le voci KO e rieseguire lo script.'
    exit 1
}
if ($SoloVerifica) {
    Write-Host 'Esito: verifica senza KO. Le voci AZIONE verranno eseguite lanciando lo script senza -SoloVerifica.'
    exit 0
}
Write-Host 'Esito: OK. Installazione per l''account standard completata.'
exit 0

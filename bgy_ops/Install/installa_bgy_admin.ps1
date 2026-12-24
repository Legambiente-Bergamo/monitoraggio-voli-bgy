<#
installa_bgy_admin.ps1 - Installazione della BGY Monitoring Suite, parte amministratore
Versione 1.0.0 - W6, 23/12/2026

Uso (PowerShell 5.1 aperto "come amministratore", dall'account amministratore):
  .\installa_bgy_admin.ps1 -UserName <account standard> [-BackupLocalRoot E:\BGY_Backup] [-SoloVerifica]

Ordine del giorno D: prima questo script, poi installa_bgy_utente.ps1 dall'account standard.

Cosa fa:
  1. controlla i prerequisiti: Python 3.12 per tutti gli utenti, PostgreSQL 17, 7-Zip, git, rclone;
  2. crea la .venv con il Python per tutti gli utenti e installa requirements-lock.txt;
  3. concede all'account standard la modifica della cartella del progetto;
  4. registra i task con registra_task_bgy.ps1 (BGY_Avvio, BGY_Backup, BGY_BackupEncrypted,
     piu BGY_BackupLocal se e indicato -BackupLocalRoot);
  5. disattiva sospensione e ibernazione con alimentazione da rete;
  6. stampa il riepilogo OK / AVVISO / AZIONE / KO.
Se un controllo e KO non modifica nulla. Con -SoloVerifica esegue solo i controlli.
Non avvia lo scheduler e non esegue i task.
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$UserName,

    [string]$BackupLocalRoot = '',

    [switch]$SoloVerifica
)

$ErrorActionPreference = 'Continue'
$bgyRoot   = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$esitiList = New-Object System.Collections.Generic.List[object]
$pyAll     = Join-Path $env:ProgramFiles 'Python312\python.exe'
$venvDir   = Join-Path $bgyRoot '.venv'
$venvPy    = Join-Path $venvDir 'Scripts\python.exe'
$reqLock   = Join-Path $bgyRoot 'requirements-lock.txt'
$regScript = Join-Path $bgyRoot 'bgy_docs\tasks_windows\registra_task_bgy.ps1'
$pgDump    = Join-Path $env:ProgramFiles 'PostgreSQL\17\bin\pg_dump.exe'
$pgSvcName = 'postgresql-x64-17'
$zipExe    = Join-Path $env:ProgramFiles '7-Zip\7z.exe'
$impCode   = "import psycopg, playwright, pandas, matplotlib; print('IMPORT_OK')"

function Add-Esito {
    param([string]$Voce, [string]$Stato, [string]$Dettaglio)
    $esitiList.Add([pscustomobject]@{ Voce = $Voce; Stato = $Stato; Dettaglio = $Dettaglio })
    $rigaE = '[{0}] {1}: {2}' -f $Stato, $Voce, $Dettaglio
    Write-Host $rigaE
}

function Get-KoCount {
    return @($esitiList | Where-Object { $_.Stato -ceq 'KO' }).Count
}

$modoTxt = if ($SoloVerifica) { 'SOLO VERIFICA (nessuna modifica)' } else { 'INSTALLAZIONE' }
$hdrTxt = '=== installa_bgy_admin.ps1 v1.0.0 - {0} ===' -f $modoTxt
Write-Host $hdrTxt
$rigaRoot = 'Radice del progetto: {0}' -f $bgyRoot
Write-Host $rigaRoot
Write-Host '--- Fase 1: controlli ---'

# 1. Diritti di amministratore
$idCorr = [Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin = (New-Object Security.Principal.WindowsPrincipal($idCorr)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) { Add-Esito 'Diritti di amministratore' 'OK' $idCorr.Name }
elseif ($SoloVerifica) { Add-Esito 'Diritti di amministratore' 'AVVISO' 'assenti: servono per l''installazione reale' }
else { Add-Esito 'Diritti di amministratore' 'KO' 'aprire PowerShell come amministratore' }

# 2. File del progetto
$fileProg = @('bgy_scheduler.py', 'bgy_avvia_headless.bat', 'requirements-lock.txt', 'bgy_docs\tasks_windows\registra_task_bgy.ps1')
$mancProg = @($fileProg | Where-Object { -not (Test-Path -LiteralPath (Join-Path $bgyRoot $_) -PathType Leaf) })
if ($mancProg.Count -eq 0) { Add-Esito 'File del progetto' 'OK' 'presenti' }
else { Add-Esito 'File del progetto' 'KO' ('mancano: ' + ($mancProg -join ', ')) }

# 3. Account standard
$utente = Get-LocalUser -Name $UserName -ErrorAction SilentlyContinue
if ($null -eq $utente) {
    Add-Esito 'Account standard' 'KO' ('account locale non trovato: ' + $UserName)
} else {
    $dettU = 'trovato, attivo={0}' -f $utente.Enabled
    Add-Esito 'Account standard' 'OK' $dettU
    if ($UserName -cnotmatch '^[A-Za-z0-9._-]+$') { Add-Esito 'Nome account' 'AVVISO' 'contiene spazi o caratteri speciali' }
    try {
        $sidUt = $utente.SID.Value
        $ammList = @(Get-LocalGroupMember -SID 'S-1-5-32-544' -ErrorAction Stop | Where-Object { $_.SID.Value -ceq $sidUt })
        if ($ammList.Count -gt 0) { Add-Esito 'Tipo di account' 'AVVISO' 'e amministratore: era previsto un account standard' }
        else { Add-Esito 'Tipo di account' 'OK' 'standard (non amministratore)' }
    } catch {
        Add-Esito 'Tipo di account' 'AVVISO' 'appartenenza agli amministratori non verificabile'
    }
}

# 4. Python 3.12 per tutti gli utenti
if (Test-Path -LiteralPath $pyAll -PathType Leaf) {
    $pyVer = [string](& $pyAll -c "import sys; print(sys.version.split()[0])")
    if ($pyVer -cmatch '^3\.12\.') { Add-Esito 'Python 3.12 per tutti gli utenti' 'OK' ($pyAll + ' ' + $pyVer) }
    else { Add-Esito 'Python 3.12 per tutti gli utenti' 'KO' ('versione inattesa: ' + $pyVer) }
} else {
    Add-Esito 'Python 3.12 per tutti gli utenti' 'KO' ('assente: ' + $pyAll + ' (installare con "Install for all users")')
}

# 5. .venv e pacchetti
$venvNuova = $false
$cfgVenv = Join-Path $venvDir 'pyvenv.cfg'
if (Test-Path -LiteralPath $cfgVenv -PathType Leaf) {
    $rigaBase = @(Get-Content -LiteralPath $cfgVenv | Where-Object { $_ -match '^\s*home\s*=' }) | Select-Object -First 1
    $baseVenv = ([string]$rigaBase -replace '^\s*home\s*=\s*', '').Trim()
    if ($baseVenv.StartsWith($env:ProgramFiles, [System.StringComparison]::OrdinalIgnoreCase)) {
        Add-Esito '.venv' 'OK' ('basata su ' + $baseVenv)
    } else {
        Add-Esito '.venv' 'KO' ('basata su un Python di un solo profilo (' + $baseVenv + '): eliminarla e rieseguire')
    }
} else {
    $venvNuova = $true
    Add-Esito '.venv' 'AZIONE' 'da creare con il Python per tutti gli utenti'
}
$impOut = ''
if (Test-Path -LiteralPath $venvPy -PathType Leaf) {
    $impOut = [string](& $venvPy -B -c $impCode 2>$null)
}
if ($impOut -cmatch 'IMPORT_OK') { Add-Esito 'Pacchetti della .venv' 'OK' 'psycopg, playwright, pandas, matplotlib importabili' }
else { Add-Esito 'Pacchetti della .venv' 'AZIONE' 'da installare da requirements-lock.txt' }

# 6. PostgreSQL 17
if (Test-Path -LiteralPath $pgDump -PathType Leaf) { Add-Esito 'PostgreSQL 17 (pg_dump)' 'OK' $pgDump }
else { Add-Esito 'PostgreSQL 17 (pg_dump)' 'KO' ('assente: ' + $pgDump + ' (installare PostgreSQL 17 con le opzioni predefinite)') }
$filtroPg = "Name='{0}'" -f $pgSvcName
$svcPg = Get-CimInstance -ClassName Win32_Service -Filter $filtroPg -ErrorAction SilentlyContinue
if ($null -eq $svcPg) {
    Add-Esito 'Servizio PostgreSQL' 'KO' ('servizio ' + $pgSvcName + ' assente')
} elseif ($svcPg.StartMode -cne 'Auto') {
    Add-Esito 'Servizio PostgreSQL' 'KO' ('avvio ' + $svcPg.StartMode + ': deve essere automatico')
} else {
    $dettPg = 'stato {0}, avvio automatico' -f $svcPg.State
    Add-Esito 'Servizio PostgreSQL' 'OK' $dettPg
}

# 7. 7-Zip, git, rclone
if (Test-Path -LiteralPath $zipExe -PathType Leaf) { Add-Esito '7-Zip' 'OK' $zipExe }
else { Add-Esito '7-Zip' 'KO' ('assente: ' + $zipExe + ' (necessario al backup cifrato)') }
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if ($gitCmd) { Add-Esito 'git' 'OK' $gitCmd.Source }
else { Add-Esito 'git' 'AVVISO' 'non trovato nel PATH' }
$rcloneTrovato = ''
$rcloneCmd = Get-Command rclone -ErrorAction SilentlyContinue
if ($rcloneCmd) {
    $rcloneTrovato = $rcloneCmd.Source
} else {
    $candidatiRc = @((Join-Path $env:ProgramFiles 'rclone\rclone.exe'), (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\rclone.exe'))
    foreach ($candRc in $candidatiRc) {
        if (Test-Path -LiteralPath $candRc -PathType Leaf) { $rcloneTrovato = $candRc; break }
    }
}
if ($rcloneTrovato -eq '') {
    Add-Esito 'rclone' 'AVVISO' 'non trovato: installarlo in modo che lo trovi anche l''account standard (verifica nello script utente)'
} elseif ($rcloneTrovato.StartsWith($env:LOCALAPPDATA, [System.StringComparison]::OrdinalIgnoreCase)) {
    Add-Esito 'rclone' 'AVVISO' ('trovato solo nel profilo corrente: ' + $rcloneTrovato)
} else {
    Add-Esito 'rclone' 'OK' $rcloneTrovato
}

# 8. Permessi dell'account standard sulla cartella del progetto
$patUtente = '\\' + [regex]::Escape($UserName) + '$'
$aclRoot = Get-Acl -LiteralPath $bgyRoot
$regoleU = @($aclRoot.Access | Where-Object {
    ($_.IdentityReference.Value -match $patUtente) -and ([string]$_.AccessControlType -ceq 'Allow') -and ([string]$_.FileSystemRights -match '(Modify|FullControl)')
})
if ($regoleU.Count -gt 0) { Add-Esito 'Permessi sul progetto' 'OK' 'l''account puo gia modificare' }
else { Add-Esito 'Permessi sul progetto' 'AZIONE' 'concedere la modifica (icacls, ereditata da cartelle e file)' }

# 9. Task
$taskList = @('BGY_Avvio', 'BGY_Backup', 'BGY_BackupEncrypted')
if ($BackupLocalRoot -ne '') { $taskList += 'BGY_BackupLocal' }
$regParam = @{ UserName = $UserName; Tasks = $taskList }
if ($BackupLocalRoot -ne '') { $regParam['BackupLocalRoot'] = $BackupLocalRoot }
Add-Esito 'Task da registrare' 'AZIONE' ($taskList -join ', ')
if ($SoloVerifica -and (Test-Path -LiteralPath $regScript -PathType Leaf)) {
    Write-Host '--- registra_task_bgy.ps1 -SoloVerifica ---'
    $global:LASTEXITCODE = 0
    try {
        & $regScript @regParam -SoloVerifica
        $codReg = $global:LASTEXITCODE
    } catch {
        $codReg = -1
        $msgReg = 'eccezione: {0}' -f $_.Exception.Message
        Write-Host $msgReg
    }
    Write-Host '--- fine registra_task_bgy.ps1 ---'
    if ($codReg -eq 0) { Add-Esito 'Verifica dei task' 'OK' 'registra_task_bgy.ps1 -SoloVerifica senza errori' }
    else { Add-Esito 'Verifica dei task' 'KO' ('registra_task_bgy.ps1 -SoloVerifica: codice ' + $codReg) }
}

# 10. Alimentazione
Add-Esito 'Sospensione e ibernazione (rete)' 'AZIONE' 'da disattivare (powercfg)'

# Fase 2: installazione
$nKo = Get-KoCount
if ($SoloVerifica) {
    Write-Host '--- Fase 2: saltata (SoloVerifica) ---'
} elseif ($nKo -gt 0) {
    Write-Host '--- Fase 2: saltata, ci sono controlli KO. Nessuna modifica eseguita. ---'
} else {
    Write-Host '--- Fase 2: installazione ---'
    $logDir = Join-Path $bgyRoot 'bgy_data\bgy_logs'
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $stampLog = Get-Date -Format 'yyyyMMdd_HHmmss'
    $logPath = Join-Path $logDir ('installa_admin_' + $stampLog + '.log')
    Start-Transcript -LiteralPath $logPath | Out-Null
    $faseOk = $true

    if ($venvNuova) {
        & $pyAll -m venv $venvDir
        $codVenv = $LASTEXITCODE
        if (($codVenv -eq 0) -and (Test-Path -LiteralPath $venvPy -PathType Leaf)) { Add-Esito 'Creazione .venv' 'OK' $venvDir }
        else { Add-Esito 'Creazione .venv' 'KO' ('codice ' + $codVenv); $faseOk = $false }
    }
    if ($faseOk) {
        & $venvPy -m pip install --disable-pip-version-check -r $reqLock
        $codPip = $LASTEXITCODE
        if ($codPip -eq 0) { Add-Esito 'Pacchetti (pip)' 'OK' 'requirements-lock.txt installato' }
        else { Add-Esito 'Pacchetti (pip)' 'KO' ('codice ' + $codPip); $faseOk = $false }
    }
    if ($faseOk) {
        $impOut2 = [string](& $venvPy -B -c $impCode 2>$null)
        if ($impOut2 -cmatch 'IMPORT_OK') { Add-Esito 'Verifica dei pacchetti' 'OK' 'importabili' }
        else { Add-Esito 'Verifica dei pacchetti' 'KO' 'import non riuscito'; $faseOk = $false }
    }
    if ($faseOk) {
        $grantArg = '{0}:(OI)(CI)M' -f $UserName
        & icacls.exe $bgyRoot /grant $grantArg | Out-Null
        $codIca = $LASTEXITCODE
        if ($codIca -eq 0) { Add-Esito 'Permessi sul progetto' 'OK' ('concessa la modifica a ' + $UserName) }
        else { Add-Esito 'Permessi sul progetto' 'KO' ('icacls codice ' + $codIca); $faseOk = $false }
    }
    if ($faseOk) {
        $global:LASTEXITCODE = 0
        try {
            & $regScript @regParam
            $codReg2 = $global:LASTEXITCODE
        } catch {
            $codReg2 = -1
            $msgReg2 = 'eccezione: {0}' -f $_.Exception.Message
            Write-Host $msgReg2
        }
        if ($codReg2 -eq 0) { Add-Esito 'Registrazione dei task' 'OK' ($taskList -join ', ') }
        else { Add-Esito 'Registrazione dei task' 'KO' ('codice ' + $codReg2); $faseOk = $false }
    }
    if ($faseOk) {
        & powercfg.exe /change standby-timeout-ac 0
        $codPw1 = $LASTEXITCODE
        & powercfg.exe /change hibernate-timeout-ac 0
        $codPw2 = $LASTEXITCODE
        if (($codPw1 -eq 0) -and ($codPw2 -eq 0)) { Add-Esito 'Sospensione e ibernazione (rete)' 'OK' 'disattivate' }
        else { Add-Esito 'Sospensione e ibernazione (rete)' 'KO' ('powercfg codici ' + $codPw1 + '/' + $codPw2) }
    }
    Stop-Transcript | Out-Null
    $rigaLog = 'Registro dell''installazione: {0}' -f $logPath
    Write-Host $rigaLog
}

# Riepilogo
Write-Host '--- Riepilogo ---'
foreach ($statoR in @('OK', 'AVVISO', 'AZIONE', 'KO')) {
    $nR = @($esitiList | Where-Object { $_.Stato -ceq $statoR }).Count
    $rigaR = '  {0}: {1}' -f $statoR, $nR
    Write-Host $rigaR
}
$nKoFin = Get-KoCount
if ($nKoFin -gt 0) {
    Write-Host 'Esito: KO. Correggere le voci KO e rieseguire lo script.'
    exit 1
}
if ($SoloVerifica) {
    Write-Host 'Esito: verifica senza KO. Le voci AZIONE verranno eseguite lanciando lo script senza -SoloVerifica.'
    exit 0
}
Write-Host 'Esito: OK. Proseguire con installa_bgy_utente.ps1 dall''account standard.'
exit 0

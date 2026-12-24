<#
.SYNOPSIS
    Registra i task schedulati della BGY Monitoring Suite su Windows.

.DESCRIPTION
    Gli XML in bgy_docs\tasks_windows\ sono modelli con segnaposto:
      {{BGY_ROOT}}               radice del progetto, ricavata dalla posizione dello script
      {{BGY_USERID}}             SID dell'account che esegue i task (parametro -UserName)
      {{BGY_BACKUP_LOCAL_ROOT}}  cartella del backup locale (parametro -BackupLocalRoot)
    Lo script compila i modelli in memoria e registra i task (LogonType=S4U).
    I file XML su disco non vengono modificati.

    Task predefiniti: BGY_Avvio, BGY_Backup, BGY_BackupEncrypted.
    BGY_BackupLocal e BGY_Supervisor si registrano solo se indicati in -Tasks.

.PARAMETER UserName
    Account Windows (standard) con cui girano i task. Obbligatorio.

.PARAMETER Tasks
    Elenco dei task da registrare.

.PARAMETER BackupLocalRoot
    Cartella del backup locale (es. E:\BGY_Backup). Obbligatorio se -Tasks include BGY_BackupLocal.

.PARAMETER SoloVerifica
    Compila e controlla i modelli, stampa i campi principali, non registra nulla.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File "bgy_docs\tasks_windows\registra_task_bgy.ps1" -UserName NOME_ACCOUNT -SoloVerifica

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File "bgy_docs\tasks_windows\registra_task_bgy.ps1" -UserName NOME_ACCOUNT

.VERSION
    v1.2.0 (P1 ripristino post-ransomware, 21/12/2026):
        - Modelli XML con segnaposto; radice da $PSScriptRoot (non dipende dalla cartella corrente)
        - SID ricavato da -UserName (obbligatorio)
        - Task selezionabili con -Tasks; default BGY_Avvio, BGY_Backup, BGY_BackupEncrypted
        - Lettura dei modelli in UTF-8 esplicito
        - Controlli: segnaposto residui, LogonType=S4U, XML valido; nessuna registrazione se un modello fallisce
        - Opzione -SoloVerifica
        - Sostituisce solo i task selezionati; segnala gli altri task BGY presenti
        - Controllo di -BackupLocalRoot: serve una cartella, non la sola unita
    v1.1.0 (SEC-04, 13/10/2026):
        - Aggiunto BGY_BackupEncrypted
        - Aggiunta verifica esistenza XML prima della registrazione
        - Gestione errori con try/catch
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$UserName,

    [ValidateSet('BGY_Avvio', 'BGY_Backup', 'BGY_BackupEncrypted', 'BGY_BackupLocal', 'BGY_Supervisor')]
    [string[]]$Tasks = @('BGY_Avvio', 'BGY_Backup', 'BGY_BackupEncrypted'),

    [string]$BackupLocalRoot = '',

    [switch]$SoloVerifica
)

$ErrorActionPreference = 'Stop'

$tasksDir    = $PSScriptRoot
$projectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$utf8        = New-Object System.Text.UTF8Encoding($false)

Write-Host ''
Write-Host '=== Registrazione task BGY Monitoring Suite (v1.2.0) ===' -ForegroundColor Cyan
Write-Host ('Radice progetto:  {0}' -f $projectRoot)
Write-Host ('Cartella modelli: {0}' -f $tasksDir)
Write-Host ('Task selezionati: {0}' -f ($Tasks -join ', '))
if ($SoloVerifica) { Write-Host 'Modalita: SOLO VERIFICA (nessuna registrazione)' -ForegroundColor Yellow }
Write-Host ''

if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'bgy_scheduler.py'))) {
    Write-Host ('ERRORE: bgy_scheduler.py non trovato in {0}' -f $projectRoot) -ForegroundColor Red
    exit 1
}

if (-not $SoloVerifica) {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Write-Host 'ERRORE: la registrazione richiede PowerShell come Amministratore.' -ForegroundColor Red
        exit 1
    }
}

try {
    $account = New-Object System.Security.Principal.NTAccount($UserName)
    $sid = $account.Translate([System.Security.Principal.SecurityIdentifier]).Value
} catch {
    Write-Host ('ERRORE: account Windows non trovato: {0}' -f $UserName) -ForegroundColor Red
    exit 1
}
Write-Host ('Account: {0} (SID {1})' -f $UserName, $sid)

if (($Tasks -contains 'BGY_BackupLocal') -and [string]::IsNullOrWhiteSpace($BackupLocalRoot)) {
    Write-Host 'ERRORE: per BGY_BackupLocal serve -BackupLocalRoot (es. E:\BGY_Backup).' -ForegroundColor Red
    exit 1
}

$BackupLocalRoot = $BackupLocalRoot.Trim().TrimEnd('\')
if (($Tasks -contains 'BGY_BackupLocal') -and ($BackupLocalRoot -notmatch '^[A-Za-z]:\\[^\\]')) {
    Write-Host 'ERRORE: -BackupLocalRoot deve essere una cartella su un disco, es. E:\BGY_Backup (non la sola unita).' -ForegroundColor Red
    exit 1
}

$valori = @{
    '{{BGY_ROOT}}'              = [System.Security.SecurityElement]::Escape($projectRoot)
    '{{BGY_USERID}}'            = $sid
    '{{BGY_BACKUP_LOCAL_ROOT}}' = [System.Security.SecurityElement]::Escape($BackupLocalRoot)
}

Write-Host ''
Write-Host '--- Compilazione modelli ---' -ForegroundColor Cyan
$compilati = [ordered]@{}
$failed = @()
foreach ($taskName in $Tasks) {
    $xmlPath = Join-Path $tasksDir ($taskName + '.xml')
    try {
        if (-not (Test-Path -LiteralPath $xmlPath)) { throw ('modello non trovato: {0}' -f $xmlPath) }
        $testo = [System.IO.File]::ReadAllText($xmlPath, $utf8)
        foreach ($k in $valori.Keys) { $testo = $testo.Replace($k, $valori[$k]) }
        if ($testo.Contains('{{')) { throw 'segnaposto non compilati' }
        if ($testo -notmatch '<LogonType>S4U</LogonType>') { throw 'LogonType S4U assente' }
        $doc = New-Object System.Xml.XmlDocument
        $doc.LoadXml($testo)
        $compilati[$taskName] = $testo
        Write-Host ('  OK modello compilato: {0}' -f $taskName) -ForegroundColor Green
    } catch {
        Write-Host ('  ERR {0}: {1}' -f $taskName, $_.Exception.Message) -ForegroundColor Red
        $failed += $taskName
    }
}

if ($failed.Count -gt 0) {
    Write-Host ''
    Write-Host 'Nessun task registrato: correggere prima i modelli.' -ForegroundColor Red
    exit $failed.Count
}

if ($SoloVerifica) {
    foreach ($taskName in $compilati.Keys) {
        Write-Host ''
        Write-Host ('--- {0}' -f $taskName)
        foreach ($m in [regex]::Matches($compilati[$taskName], '(?s)<(Command|Arguments|WorkingDirectory|UserId|LogonType)>(.*?)</\1>')) {
            Write-Host ('  {0} = [{1}]' -f $m.Groups[1].Value, $m.Groups[2].Value)
        }
    }
    Write-Host ''
    Write-Host ('Verifica completata: {0} modelli validi, nessun task registrato.' -f $compilati.Count)
    exit 0
}

Write-Host ''
Write-Host '--- Registrazione task ---' -ForegroundColor Cyan
$registered = @()
foreach ($taskName in $compilati.Keys) {
    try {
        Register-ScheduledTask -TaskName $taskName -Xml $compilati[$taskName] -Force | Out-Null
        Write-Host ('  OK Registrato: {0}' -f $taskName) -ForegroundColor Green
        $registered += $taskName
    } catch {
        Write-Host ('  ERR Errore su {0}: {1}' -f $taskName, $_.Exception.Message) -ForegroundColor Red
        $failed += $taskName
    }
}

Write-Host ''
Write-Host '--- Stato finale ---' -ForegroundColor Cyan
foreach ($taskName in $compilati.Keys) {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($task) {
        $info = Get-ScheduledTaskInfo -TaskName $taskName
        Write-Host ('  OK {0}' -f $taskName)
        Write-Host ('       Stato:      {0}' -f $task.State)
        Write-Host ('       Utente:     {0}' -f $task.Principal.UserId)
        Write-Host ('       LogonType:  {0}' -f $task.Principal.LogonType)
        Write-Host ('       Prossima:   {0}' -f $info.NextRunTime)
    } else {
        Write-Host ('  ERR {0} non trovato' -f $taskName) -ForegroundColor Red
    }
}

$altri = @(Get-ScheduledTask -TaskName 'BGY_*' -ErrorAction SilentlyContinue | Where-Object { $Tasks -notcontains $_.TaskName })
if ($altri.Count -gt 0) {
    Write-Host ''
    Write-Host ('Altri task BGY gia presenti (non toccati): {0}' -f (($altri | ForEach-Object { $_.TaskName }) -join ', ')) -ForegroundColor Yellow
}

Write-Host ''
Write-Host ('=' * 60) -ForegroundColor Cyan
Write-Host ('Registrati: {0} ({1})' -f $registered.Count, ($registered -join ', '))
if ($failed.Count -gt 0) {
    Write-Host ('Falliti:    {0} ({1})' -f $failed.Count, ($failed -join ', ')) -ForegroundColor Red
}

exit $failed.Count

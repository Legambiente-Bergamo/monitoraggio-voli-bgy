# bgy_supervisor.ps1 - Supervisor della BGY Monitoring Suite
# Versione 2.0.0 - 27/12/2026 - Cantiere GUI, opzione D
#
# Eseguito dal task BGY_Supervisor ogni 15 minuti, senza privilegi.
# Sorveglia:
#   scheduler: scheduler.lock con PID vivo di un processo python
#   watchdog : battito in watchdog_state.json (last_check recente)
# Decisione:
#   scheduler fermo e watchdog fermo     -> lancia bgy_avvia_headless.bat
#   watchdog fermo, scheduler vivo o N/D -> avvia solo bgy_watchdog.py
#   watchdog vivo                        -> nessuna azione (lo scheduler lo riavvia il watchdog)
#   watchdog N/D                         -> nessuna azione, solo log
# Dopo ogni avvio verifica l'esito e scrive nel log l'esito vero (OK / ERRORE).
# Non usa WMI, non legge righe di comando, non termina processi,
# non scrive nel lock ne' nella configurazione.
# Codici di uscita: 0 nessuna azione o OK, 1 ERRORE, 2 prerequisiti mancanti,
# 3 cartella dei log assente.

$ErrorActionPreference = 'Stop'

$ProjectRoot    = Split-Path -Parent $PSScriptRoot
$LogsDir        = Join-Path $ProjectRoot 'bgy_data\bgy_logs'
$LockFile       = Join-Path $LogsDir 'scheduler.lock'
$StateFile      = Join-Path $LogsDir 'watchdog_state.json'
$BootLog        = Join-Path $LogsDir 'headless_boot.log'
$LogFile        = Join-Path $LogsDir 'supervisor.log'
$ConfigFile     = Join-Path $ProjectRoot 'bgy_config\config_data.json'
$HeadlessBat    = Join-Path $ProjectRoot 'bgy_avvia_headless.bat'
$VenvPython     = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$WatchdogScript = Join-Path $ProjectRoot 'bgy_watchdog.py'

$DefaultIntervalSec = 300      # check_interval_sec di riserva
$MinThresholdSec    = 60       # soglia minima accettata
$BootGraceSec       = 300      # avvio recente in corso: nessuna azione
$BatWaitSec         = 90       # attesa massima del .bat
$VerifyMaxSec       = 180      # durata massima della verifica, dal lancio
$VerifyPollSec      = 10
$LogMaxBytes        = 1048576  # oltre 1 MB: supervisor.log -> supervisor.log.old

function Write-Log([string]$Message) {
    # Il log non deve mai interrompere il supervisor.
    try {
        if ((Test-Path -LiteralPath $LogFile) -and ((Get-Item -LiteralPath $LogFile).Length -gt $LogMaxBytes)) {
            Move-Item -LiteralPath $LogFile -Destination ($LogFile + '.old') -Force
        }
        $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' - ' + $Message + "`r`n"
        [System.IO.File]::AppendAllText($LogFile, $line, (New-Object System.Text.UTF8Encoding($false)))
    } catch {
        [void]$_
    }
}

function Format-State($State) {
    if ($State.Alive -eq $true)  { return 'vivo (' + $State.Detail + ')' }
    if ($State.Alive -eq $false) { return 'fermo (' + $State.Detail + ')' }
    return 'N/D (' + $State.Detail + ')'
}

function Get-ThresholdSec {
    $fallback = 3 * $DefaultIntervalSec
    try {
        $cfg = [System.IO.File]::ReadAllText($ConfigFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        $wd = $cfg.watchdog
        if ($null -ne $wd) {
            $n = 0
            if (($null -ne $wd.heartbeat_stale_sec) -and [int]::TryParse([string]$wd.heartbeat_stale_sec, [ref]$n) -and ($n -ge $MinThresholdSec)) {
                return @{ Sec = $n; Note = 'watchdog.heartbeat_stale_sec' }
            }
            $n = 0
            if (($null -ne $wd.check_interval_sec) -and [int]::TryParse([string]$wd.check_interval_sec, [ref]$n) -and ($n -gt 0)) {
                return @{ Sec = [Math]::Max($MinThresholdSec, 3 * $n); Note = '3 x check_interval_sec' }
            }
        }
        return @{ Sec = $fallback; Note = 'chiavi assenti o non valide, valore di riserva' }
    } catch {
        return @{ Sec = $fallback; Note = 'config_data.json non leggibile, valore di riserva' }
    }
}

function Get-SchedulerStatus {
    if (-not (Test-Path -LiteralPath $LockFile)) {
        return @{ Alive = $false; ProcId = $null; Detail = 'lock assente' }
    }
    try {
        $raw = [System.IO.File]::ReadAllText($LockFile).Trim()
    } catch {
        return @{ Alive = $null; ProcId = $null; Detail = 'lock non leggibile' }
    }
    $procId = 0
    if ((-not [int]::TryParse($raw, [ref]$procId)) -or ($procId -le 0)) {
        return @{ Alive = $null; ProcId = $null; Detail = 'contenuto del lock non valido' }
    }
    try {
        $proc = Get-Process -Id $procId -ErrorAction Stop
    } catch {
        return @{ Alive = $false; ProcId = $procId; Detail = ('PID ' + $procId + ' non attivo') }
    }
    if ($proc.ProcessName -notmatch '^pythonw?$') {
        return @{ Alive = $false; ProcId = $procId; Detail = ('PID ' + $procId + ' riassegnato a ' + $proc.ProcessName) }
    }
    return @{ Alive = $true; ProcId = $procId; Detail = ('PID ' + $procId) }
}

function Get-WatchdogStatus([int]$ThresholdSec, [datetime]$NotBefore) {
    if (-not (Test-Path -LiteralPath $StateFile)) {
        return @{ Alive = $false; Last = $null; Detail = 'watchdog_state.json assente' }
    }
    try {
        $state = [System.IO.File]::ReadAllText($StateFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
    } catch {
        return @{ Alive = $null; Last = $null; Detail = 'watchdog_state.json non leggibile' }
    }
    $last = [datetime]::MinValue
    if ($state.last_check -is [datetime]) {
        $last = $state.last_check
    } else {
        $txt = [string]$state.last_check
        $ok = [datetime]::TryParse($txt, [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::AssumeLocal, [ref]$last)
        if (-not $ok) {
            return @{ Alive = $null; Last = $null; Detail = ('last_check non interpretabile: ' + $txt) }
        }
    }
    $age = [int]((Get-Date) - $last).TotalSeconds
    $stamp = $last.ToString('yyyy-MM-dd HH:mm:ss')
    if ($age -lt -300) {
        return @{ Alive = $null; Last = $last; Detail = ('battito ' + $stamp + ' nel futuro') }
    }
    if ($last -lt $NotBefore) {
        return @{ Alive = $false; Last = $last; Detail = ('battito ' + $stamp + ' precedente al lancio') }
    }
    if ($age -gt $ThresholdSec) {
        return @{ Alive = $false; Last = $last; Detail = ('battito ' + $stamp + ', vecchio di ' + $age + ' s (soglia ' + $ThresholdSec + ' s)') }
    }
    if ($state.manual -eq $true) {
        return @{ Alive = $null; Last = $last; Detail = ('battito ' + $stamp + ' da check manuale') }
    }
    return @{ Alive = $true; Last = $last; Detail = ('battito ' + $stamp) }
}

function Wait-Verify([datetime]$LaunchTime, [bool]$NeedScheduler, [int]$ThresholdSec) {
    $deadline = $LaunchTime.AddSeconds($VerifyMaxSec)
    while ($true) {
        $s = Get-SchedulerStatus
        if ($NeedScheduler -and ($s.Alive -eq $true)) {
            try {
                $lockTime = (Get-Item -LiteralPath $LockFile).LastWriteTime
                if ($lockTime -lt $LaunchTime.AddSeconds(-2)) {
                    $s = @{ Alive = $false; ProcId = $s.ProcId; Detail = ('lock non aggiornato dopo il lancio (PID ' + $s.ProcId + ')') }
                }
            } catch {
                $s = @{ Alive = $null; ProcId = $s.ProcId; Detail = 'data del lock non leggibile' }
            }
        }
        $w = Get-WatchdogStatus $ThresholdSec $LaunchTime
        $sOk = (-not $NeedScheduler) -or ($s.Alive -eq $true)
        if ($sOk -and ($w.Alive -eq $true)) { break }
        if ((Get-Date) -ge $deadline) { break }
        Start-Sleep -Seconds $VerifyPollSec
    }
    return @{ S = $s; W = $w }
}

try {
    if (-not (Test-Path -LiteralPath $LogsDir)) { exit 3 }

    $th = Get-ThresholdSec
    $thText = 'soglia battito ' + $th.Sec + ' s, ' + $th.Note
    $s = Get-SchedulerStatus
    $w = Get-WatchdogStatus $th.Sec ([datetime]::MinValue)

    if ($w.Alive -eq $true) {
        if ($s.Alive -ne $true) {
            Write-Log ('INFO: watchdog ' + (Format-State $w) + ', scheduler ' + (Format-State $s) + ': nessuna azione, il riavvio dello scheduler spetta al watchdog.')
        }
        exit 0
    }

    if ($null -eq $w.Alive) {
        Write-Log ('N/D: stato del watchdog non determinabile (' + $w.Detail + '), scheduler ' + (Format-State $s) + ': nessuna azione.')
        exit 0
    }

    # Da qui il watchdog risulta fermo.
    if (Test-Path -LiteralPath $BootLog) {
        $bootAge = [int]((Get-Date) - (Get-Item -LiteralPath $BootLog).LastWriteTime).TotalSeconds
        if (($bootAge -ge 0) -and ($bootAge -lt $BootGraceSec)) {
            Write-Log ('INFO: watchdog ' + (Format-State $w) + ', ma headless_boot.log aggiornato ' + $bootAge + ' s fa: avvio probabilmente in corso, nessuna azione.')
            exit 0
        }
    }

    if (-not (Test-Path -LiteralPath $VenvPython)) {
        Write-Log 'ERRORE: .venv\Scripts\python.exe non trovato: impossibile avviare la Suite.'
        exit 2
    }

    if ($s.Alive -eq $false) {
        if (-not (Test-Path -LiteralPath $HeadlessBat)) {
            Write-Log 'ERRORE: bgy_avvia_headless.bat non trovato: impossibile avviare la Suite.'
            exit 2
        }
        Write-Log ('AZIONE: scheduler ' + (Format-State $s) + ', watchdog ' + (Format-State $w) + ' (' + $thText + '). Lancio bgy_avvia_headless.bat.')
        $launch = Get-Date
        $bat = Start-Process -FilePath $HeadlessBat -WorkingDirectory $ProjectRoot -WindowStyle Hidden -PassThru
        $null = $bat.Handle
        if ($bat.WaitForExit($BatWaitSec * 1000)) {
            $code = $bat.ExitCode
            if ($code -eq 1) { Write-Log 'ERRORE: bgy_avvia_headless.bat terminato con codice 1 (PostgreSQL non pronto dopo 60 s). Suite non avviata.'; exit 1 }
            if ($code -eq 2) { Write-Log 'ERRORE: bgy_avvia_headless.bat terminato con codice 2 (.venv non trovata). Suite non avviata.'; exit 1 }
            if ($code -ne 0) { Write-Log ('ERRORE: bgy_avvia_headless.bat terminato con codice ' + $code + '.'); exit 1 }
        } else {
            Write-Log ('INFO: bgy_avvia_headless.bat non terminato entro ' + $BatWaitSec + ' s, proseguo con la verifica.')
        }
        $v = Wait-Verify $launch $true $th.Sec
        $elapsed = [int]((Get-Date) - $launch).TotalSeconds
        if (($v.S.Alive -eq $true) -and ($v.W.Alive -eq $true)) {
            Write-Log ('OK: scheduler ' + $v.S.Detail + ', watchdog ' + $v.W.Detail + ' (verifica dopo ' + $elapsed + ' s).')
            exit 0
        }
        Write-Log ('ERRORE: verifica dopo ' + $elapsed + ' s - scheduler ' + (Format-State $v.S) + ', watchdog ' + (Format-State $v.W) + '.')
        exit 1
    }

    # Watchdog fermo, scheduler vivo o N/D: si avvia solo il watchdog.
    if (-not (Test-Path -LiteralPath $WatchdogScript)) {
        Write-Log 'ERRORE: bgy_watchdog.py non trovato: impossibile avviare il watchdog.'
        exit 2
    }
    Write-Log ('AZIONE: watchdog ' + (Format-State $w) + ', scheduler ' + (Format-State $s) + ' (' + $thText + '). Avvio del solo watchdog.')
    $launch = Get-Date
    Start-Process -FilePath $VenvPython -ArgumentList 'bgy_watchdog.py' -WorkingDirectory $ProjectRoot -WindowStyle Hidden | Out-Null
    $v = Wait-Verify $launch $false $th.Sec
    $elapsed = [int]((Get-Date) - $launch).TotalSeconds
    if ($v.W.Alive -eq $true) {
        Write-Log ('OK: watchdog ' + $v.W.Detail + ', scheduler ' + (Format-State $v.S) + ' (verifica dopo ' + $elapsed + ' s).')
        exit 0
    }
    Write-Log ('ERRORE: verifica dopo ' + $elapsed + ' s - watchdog ' + (Format-State $v.W) + ', scheduler ' + (Format-State $v.S) + '.')
    exit 1
} catch {
    Write-Log ('ERRORE: supervisor interrotto: ' + $_.Exception.Message)
    exit 1
}

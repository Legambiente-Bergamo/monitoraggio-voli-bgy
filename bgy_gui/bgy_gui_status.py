"""
bgy_gui/bgy_gui_status.py - Stato di scheduler e watchdog, in sola lettura.
Versione 1.0.0 (Cantiere GUI, V3e-1)

- scheduler: attivo se il PID in scheduler.lock e' un processo python vivo
- watchdog : attivo se last_check in watchdog_state.json e' recente, con la
  stessa soglia di bgy_supervisor.ps1: heartbeat_stale_sec se >= 60,
  altrimenti max(60, 3 * check_interval_sec), altrimenti 900 s
- nessun processo viene avviato o terminato
- esiti possibili: "attivo", "fermo", "nd" (mai "fermo" se l'informazione manca)
"""
import json
import os
import subprocess as sp
from datetime import datetime

from bgy_core.bgy_config_manager import config_manager
from bgy_core.bgy_paths import LOGS_DIR

SCHEDULER_LOCK_FILE = os.path.join(LOGS_DIR, "scheduler.lock")
WATCHDOG_STATE_FILE = os.path.join(LOGS_DIR, "watchdog_state.json")
DEFAULT_STALE_SEC = 900
MIN_THRESHOLD_SEC = 60


def _is_python_pid_alive(pid):
    """True se pid e' un processo python vivo (tasklist in formato CSV,
    indipendente dalla lingua di Windows; PID esatto e nome controllati)."""
    if not pid:
        return False
    try:
        result = sp.run(
            ["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=5,
        )
        for line in (result.stdout or "").splitlines():
            if not line.strip():
                continue
            fields = line.strip().lstrip('"').split('","')
            if len(fields) >= 2 and fields[1] == str(int(pid)) \
                    and fields[0].lower().startswith("python"):
                return True
        return False
    except Exception:
        return False


def _watchdog_stale_sec():
    """Soglia del battito, stessa logica di bgy_supervisor.ps1."""
    try:
        wd = config_manager.get_watchdog_config() or {}
        n = wd.get("heartbeat_stale_sec")
        if isinstance(n, (int, float)) and n >= MIN_THRESHOLD_SEC:
            return int(n)
        n = wd.get("check_interval_sec")
        if isinstance(n, (int, float)) and n > 0:
            return max(MIN_THRESHOLD_SEC, 3 * int(n))
    except Exception:
        pass
    return DEFAULT_STALE_SEC


def stato_scheduler():
    """Ritorna {'stato': 'attivo'|'fermo'|'nd', 'pid': int|None, 'dettaglio': str}."""
    try:
        if not os.path.exists(SCHEDULER_LOCK_FILE):
            return {"stato": "fermo", "pid": None, "dettaglio": "lock assente"}
        with open(SCHEDULER_LOCK_FILE, "r", encoding="utf-8") as f:
            content = f.read().strip()
        pid = int(content) if content.isdigit() else None
        if pid is None:
            return {"stato": "nd", "pid": None, "dettaglio": "lock non leggibile"}
        if _is_python_pid_alive(pid):
            return {"stato": "attivo", "pid": pid, "dettaglio": "PID " + str(pid)}
        return {"stato": "fermo", "pid": None, "dettaglio": "PID " + str(pid) + " non attivo"}
    except Exception as e:
        return {"stato": "nd", "pid": None, "dettaglio": "errore: " + str(e)}


def stato_watchdog():
    """Ritorna {'stato': 'attivo'|'fermo'|'nd', 'eta_sec': int|None, 'dettaglio': str}."""
    try:
        if not os.path.exists(WATCHDOG_STATE_FILE):
            return {"stato": "nd", "eta_sec": None, "dettaglio": "stato assente"}
        with open(WATCHDOG_STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        last = state.get("last_check")
        if not last:
            return {"stato": "nd", "eta_sec": None, "dettaglio": "last_check assente"}
        dt = datetime.fromisoformat(str(last))
        age = int((datetime.now() - dt).total_seconds())
        soglia = _watchdog_stale_sec()
        dettaglio = "ultimo check {0} min fa (soglia {1} min)".format(age // 60, soglia // 60)
        if age <= soglia:
            return {"stato": "attivo", "eta_sec": age, "dettaglio": dettaglio}
        return {"stato": "fermo", "eta_sec": age, "dettaglio": dettaglio}
    except Exception as e:
        return {"stato": "nd", "eta_sec": None, "dettaglio": "errore: " + str(e)}

#!/usr/bin/env python3
"""
=============================================================================
  ITQ — GENERADOR DE REPORTE EJECUTIVO ZABBIX  (versión modular v3.2 — Fix SLA & UI)
=============================================================================
Dependencias:
    pip install requests reportlab

Variables de entorno opcionales (modo silencioso / CI):
    ZABBIX_URL       → URL API  (default: https://sim.itqlatam.com/api_jsonrpc.php)
    ZABBIX_USER      → Usuario
    ZABBIX_PASSWORD  → Contraseña
    ZABBIX_GROUP     → Nombre exacto del grupo (omite menú de grupo)
    ZABBIX_DIAS      → Días a analizar: 7 / 15 / 30 / 90 (omite menú de período)
    ZABBIX_TZ        → Zona horaria IANA del servidor Zabbix (ej: America/Santiago)
=============================================================================
"""

import os
import sys
import requests
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from reportlab.lib.pagesizes import letter
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                Table, TableStyle, PageBreak, HRFlowable)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.graphics.shapes import Drawing, Rect, String, Line
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.charts.legends import Legend


# =============================================================================
#  SOPORTE DE ZONA HORARIA
# =============================================================================
_TZ_NAME = os.getenv("ZABBIX_TZ", "")
_TZ = None
if _TZ_NAME:
    try:
        from zoneinfo import ZoneInfo
        _TZ = ZoneInfo(_TZ_NAME)
        print(f"  ✓ Zona horaria configurada: {_TZ_NAME}")
    except Exception as _tz_err:
        print(f"[ADVERTENCIA] ZABBIX_TZ='{_TZ_NAME}' no pudo cargarse: {_tz_err}")

def _now():
    return datetime.now(_TZ) if _TZ else datetime.now()

def _localize(dt):
    if _TZ is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=_TZ)


# =============================================================================
#  CONFIGURACIÓN GLOBAL
# =============================================================================
ZABBIX_URL = os.getenv("ZABBIX_URL",      "https://sim.itqlatam.com/api_jsonrpc.php")
USER       = os.getenv("ZABBIX_USER",     "enrique.burotto")
PASSWORD   = os.getenv("ZABBIX_PASSWORD", "oOB95904")

# Paleta de colores corporativa ITQ
C_PRIM    = colors.HexColor("#0F3C5F")
C_SEC     = colors.HexColor("#7CB342")
C_WARN    = colors.HexColor("#FFB300")
C_HIGH    = colors.HexColor("#F4511E")
C_CRIT    = colors.HexColor("#E53935")
C_OK      = colors.HexColor("#43A047")
C_BG      = colors.HexColor("#F5F5F5")
C_BG2     = colors.HexColor("#EBF5FB")
C_WIN_CPU = colors.HexColor("#1565C0")
C_WIN_RAM = colors.HexColor("#6A1B9A")
C_F5_CPU  = colors.HexColor("#00796B")
C_F5_RAM  = colors.HexColor("#EF6C00")
C_NA      = colors.HexColor("#9E9E9E")

KEYS_WIN  = ["perf_counter", "wmi.", "service.info", "vm.memory.size"]
KEYS_F5   = ["f5", "bigip", "ltm", "gtm", "sysstat", "ltmpool", "sysglobal", "1.3.6.1.4.1.3375"]
F5_TPL_KW = ["f5", "big-ip", "bigip", "ltm", "gtm", "f5 networks"]

PLAT_LABEL = {
    "F5"     : "F5 Big-IP",
    "Windows": "Windows Server",
    "Linux"  : "Linux Enterprise",
    "SNMP"   : "Red / SNMP",
}

SECCIONES = [
    ("resumenes",       "Sección Resúmenes         — KPIs globales, SLA e inventario"),
    ("indicadores",     "Indicadores - Almacenamiento — Top 10 + gráficos históricos CPU/RAM/Disco"),
    ("componentes",     "Detalle De Componentes     — Estadísticas por plataforma y componente"),
    ("hosts",           "Detalle De Hosts           — Tabla completa por host (CPU/RAM/Disco/SLA)"),
    ("incidencias",     "Detalle Incidencias        — Listado de TODOS los eventos del período (sev. 0-5)"),
    ("tendencia",       "Tendencia de Alertas       — Evolución diaria de eventos por severidad"),
    ("intervenciones",  "Detalle De Intervenciones  — Registro de acciones y acknowledgments NOC"),
    ("recomendaciones", "Recomendaciones            — Acciones sugeridas automáticas"),
]

ORDEN_SECS = [
    "resumenes", "indicadores", "componentes",
    "hosts", "incidencias", "tendencia", "intervenciones", "recomendaciones",
]

INDICE_MAP = {
    "resumenes"      : "Sección Resúmenes",
    "indicadores"    : "Indicadores — Almacenamiento y Performance",
    "componentes"    : "Detalle De Componentes",
    "hosts"          : "Detalle De Hosts",
    "incidencias"    : "Detalle Incidencias",
    "tendencia"      : "Tendencia de Alertas",
    "intervenciones" : "Detalle De Intervenciones",
    "recomendaciones": "Recomendaciones",
}

SEV_MAP = {
    "0": "INFO", "1": "INFO", "2": "WARNING",
    "3": "AVERAGE", "4": "HIGH", "5": "DISASTER", "6": "DISASTER",
}
SEV_COLOR_KEY = {
    "DISASTER": "td_crit", "HIGH": "td_grave",
    "AVERAGE": "td_warn",  "WARNING": "td_warn", "INFO": "td",
}
ORDEN_SEV = ["DISASTER", "HIGH", "AVERAGE", "WARNING", "INFO"]


# =============================================================================
#  MÓDULO 1 — CLIENTE API ZABBIX
# =============================================================================
def zabbix_api(method: str, params: dict, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    payload = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    try:
        r = requests.post(ZABBIX_URL, headers=headers, json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            err = data["error"]
            print(f"  [ZABBIX ERROR] {method} → código {err.get('code')} "
                  f"| {err.get('message','')} | {err.get('data','')}")
            return {"result": []}
        return data
    except Exception as e:
        print(f"  [API ERROR] {method}: {e}")
        return {"result": []}

def api_login() -> str:
    res = zabbix_api("user.login", {"username": USER, "password": PASSWORD})
    if "result" not in res or not res["result"]:
        print("Error crítico: autenticación fallida. Verifique credenciales.")
        sys.exit(1)
    return res["result"]


# =============================================================================
#  MÓDULO 2 — CLASIFICADOR / DESPACHADOR
# =============================================================================
def clasificar_host(items: list, templates: list) -> str:
    for tpl in templates:
        if any(kw in tpl.get("name", "").lower() for kw in F5_TPL_KW): return "F5"
    for it in items:
        k = it.get("key_", "").lower(); n = it.get("name", "").lower()
        if any(kw in k or kw in n for kw in KEYS_F5): return "F5"
    for it in items:
        if any(kw in it.get("key_", "").lower() for kw in KEYS_WIN): return "Windows"
    snmp  = sum(1 for i in items if "snmp" in i.get("key_", "").lower())
    agent = sum(1 for i in items if "snmp" not in i.get("key_", "").lower())
    if snmp > 0 and agent == 0: return "SNMP"
    return "Linux"

def despachar_metricas(platform: str, token: str, items: list, ts_from: int, ts_till: int) -> dict:
    DISPATCH = {"F5": _metricas_f5, "Windows": _metricas_so, "Linux": _metricas_so, "SNMP": _metricas_snmp}
    return DISPATCH.get(platform, _metricas_so)(token, items, ts_from, ts_till)


# =============================================================================
#  MÓDULO 3 — RECOLECTORES DE MÉTRICAS
# =============================================================================
def _history_get(token, item_id, ts_from, ts_till):
    for hist_type in [0, 3]:
        vals = zabbix_api("history.get", {
            "output": "extend", "itemids": item_id,
            "time_from": ts_from, "time_till": ts_till,
            "history": hist_type, "sortfield": "clock", "sortorder": "ASC", "limit": 2000,
        }, token).get("result", [])
        if vals: return vals
    return []

def _trend(token, item_id, ts_from, ts_till):
    if not item_id: return 0.0, []
    vals = zabbix_api("trend.get", {
        "output": "extend", "itemids": item_id,
        "time_from": ts_from, "time_till": ts_till,
        "sortfield": "clock", "sortorder": "ASC",
    }, token).get("result", [])
    if vals:
        pts = [(int(v["clock"]), float(v["value_avg"])) for v in vals]
        return round(sum(p[1] for p in pts) / len(pts), 2), pts
    vals = _history_get(token, item_id, ts_from, ts_till)
    if vals:
        pts = [(int(v["clock"]), float(v["value"])) for v in vals]
        return round(sum(p[1] for p in pts) / len(pts), 2), pts
    return 0.0, []

def _es_porcentaje(item):
    units = item.get("units", "").strip()
    key   = item.get("key_", "").lower()
    name  = item.get("name", "").lower()
    if units == "%": return True
    if any(k in key for k in ["pused", "util", "utilization", "percent", "ratio"]): return True
    if any(k in name for k in ["utilization", "percent used"]): return True
    return False

def _mejor_item(items, tipo):
    if tipo == "CPU":
        cands = [i for i in items if "cpu" in i["key_"].lower() or "processor" in i["key_"].lower()]
        for c in cands:
            if _es_porcentaje(c): return c["itemid"]
        return cands[0]["itemid"] if cands else None

    if tipo == "RAM":
        cands = [i for i in items if "memory" in i["key_"].lower() or "mem" in i["key_"].lower()]
        for c in cands:
            if _es_porcentaje(c): return c["itemid"]
        for c in cands:
            k = c["key_"].lower()
            if "used" in k and not any(x in k for x in ["total","free","avail","cached","buffer"]):
                return c["itemid"]
        cands2 = [c for c in cands if not any(x in c["key_"].lower() for x in ["free","avail","cached","buffer"])]
        return cands2[0]["itemid"] if cands2 else (cands[0]["itemid"] if cands else None)

    if tipo == "DISK":
        cands = [i for i in items if "vfs.fs" in i["key_"].lower() or "disk" in i["key_"].lower() or "storage" in i["key_"].lower()]
        for c in cands:
            if _es_porcentaje(c): return c["itemid"]
        return cands[0]["itemid"] if cands else None
    return None

def _mejor_item_f5(items, tipo):
    MAP = {
        "CPU":        ["sysstatcpuusageratio1m","sysstatcpuusageratio5m","sysstatcpuusageratio5s","f5.cpu","cpuusage","1.3.6.1.4.1.3375.2.1.1.2.1.44"],
        "RAM":        ["sysstatmemoryused","sysglobalmemorytotalusedkb","f5.memory.used","memoryused","1.3.6.1.4.1.3375.2.1.1.2.1.45"],
        "RAM_TOTAL":  ["sysstatmemorytotal","sysglobalmemorytotalkb","f5.memory.total","memorytotal","1.3.6.1.4.1.3375.2.1.1.2.1.107"],
        "CONNECTIONS":["sysstatclientcurconns","ltmclientconncurconns","sysclientcurconns","clientcurconns","1.3.6.1.4.1.3375.2.1.1.2.1.8"],
        "THROUGHPUT": ["sysstatclientbytesin","clientbytesin","1.3.6.1.4.1.3375.2.1.1.2.1.6"],
        "DISK":       ["sysstorage","f5.disk","storage"],
    }
    def _buscar(key_tipo):
        for kw in MAP.get(key_tipo, []):
            for it in items:
                if kw in it["key_"].lower() or kw in it.get("name", "").lower(): return it
        return None

    if tipo == "CPU":
        cands = [i for i in items if any(kw in i["key_"].lower() or kw in i.get("name","").lower() for kw in ["cpu","processor","sysstat"])]
        for c in cands:
            if _es_porcentaje(c): return c["itemid"]
        it = _buscar("CPU"); return it["itemid"] if it else None
    if tipo in ("RAM", "RAM_TOTAL", "CONNECTIONS", "THROUGHPUT", "DISK"):
        it = _buscar(tipo); return it["itemid"] if it else None
    return None

def _normalizar_pct(avg, pts, items, token, ts_from, ts_till, frag):
    if avg <= 100.0: return avg, pts
    item_tot = next((i for i in items if frag in i["key_"].lower() and "total" in i["key_"].lower() and "free" not in i["key_"].lower()), None)
    if item_tot:
        tot_avg, _ = _trend(token, item_tot["itemid"], ts_from, ts_till)
        if tot_avg > 0:
            return round(min(100.0, (avg/tot_avg)*100), 2), [(x, min(100.0,(y/tot_avg)*100)) for x,y in pts]
    return 0.0, []

def _metricas_so(token, items, ts_from, ts_till):
    cpu_id = _mejor_item(items, "CPU"); ram_id = _mejor_item(items, "RAM"); dsk_id = _mejor_item(items, "DISK")
    cpu_avg, cpu_pts = _trend(token, cpu_id, ts_from, ts_till)
    ram_avg, ram_pts = _trend(token, ram_id, ts_from, ts_till)
    dsk_avg, dsk_pts = _trend(token, dsk_id, ts_from, ts_till)
    ram_avg, ram_pts = _normalizar_pct(ram_avg, ram_pts, items, token, ts_from, ts_till, "mem")
    dsk_avg, dsk_pts = _normalizar_pct(dsk_avg, dsk_pts, items, token, ts_from, ts_till, "vfs.fs")
    return {
        "cpu": min(100.0, max(0.0, cpu_avg)), "ram": min(100.0, max(0.0, ram_avg)),
        "disk": min(100.0, max(0.0, dsk_avg)), "cpu_pts": cpu_pts, "ram_pts": ram_pts,
        "connections": None, "throughput": None, "conn_pts": [], "metricas_na": {"connections", "throughput"},
    }

def _metricas_f5(token, items, ts_from, ts_till):
    cpu_id     = _mejor_item_f5(items, "CPU"); ram_id = _mejor_item_f5(items, "RAM")
    ram_tot_id = _mejor_item_f5(items, "RAM_TOTAL"); dsk_id = _mejor_item_f5(items, "DISK")
    conn_id    = _mejor_item_f5(items, "CONNECTIONS"); tput_id = _mejor_item_f5(items, "THROUGHPUT")
    cpu_avg,  cpu_pts  = _trend(token, cpu_id,  ts_from, ts_till)
    ram_avg,  ram_pts  = _trend(token, ram_id,  ts_from, ts_till)
    dsk_avg,  _        = _trend(token, dsk_id,  ts_from, ts_till)
    conn_avg, conn_pts = _trend(token, conn_id, ts_from, ts_till)
    tput_avg, _        = _trend(token, tput_id, ts_from, ts_till)
    if 0 < cpu_avg <= 1.0:
        cpu_avg = cpu_avg * 100; cpu_pts = [(x, y*100) for x,y in cpu_pts]
    if ram_avg > 100.0:
        if ram_tot_id:
            tot_avg, _ = _trend(token, ram_tot_id, ts_from, ts_till)
            if tot_avg > 0:
                ram_avg = min(100.0, (ram_avg/tot_avg)*100)
                ram_pts = [(x, min(100.0,(y/tot_avg)*100)) for x,y in ram_pts]
            else:
                ram_avg, ram_pts = _normalizar_pct(ram_avg, ram_pts, items, token, ts_from, ts_till, "mem")
        else:
            ram_avg, ram_pts = _normalizar_pct(ram_avg, ram_pts, items, token, ts_from, ts_till, "mem")
    disk_valor = min(100.0, max(0.0, dsk_avg)) if dsk_id else None
    return {
        "cpu": min(100.0, max(0.0, cpu_avg)), "ram": min(100.0, max(0.0, ram_avg)),
        "disk": disk_valor, "cpu_pts": cpu_pts, "ram_pts": ram_pts,
        "connections": round(conn_avg), "throughput": round(tput_avg), "conn_pts": conn_pts,
        "metricas_na": {"disk"} if disk_valor is None else set(),
    }

def _metricas_snmp(token, items, ts_from, ts_till):
    cpu_id = next((i["itemid"] for i in items if any(k in i["key_"].lower() for k in ["hrcpuload","cpuload","cpu","processor"])), None)
    ram_id = next((i["itemid"] for i in items if any(k in i["key_"].lower() for k in ["hrstorage","memory","mem"])), None)
    cpu_avg, cpu_pts = _trend(token, cpu_id, ts_from, ts_till)
    ram_avg, ram_pts = _trend(token, ram_id, ts_from, ts_till)
    return {
        "cpu": min(100.0, max(0.0, cpu_avg)), "ram": min(100.0, max(0.0, ram_avg)),
        "disk": None, "cpu_pts": cpu_pts, "ram_pts": ram_pts,
        "connections": None, "throughput": None, "conn_pts": [],
        "metricas_na": {"disk", "connections", "throughput"},
    }


# =============================================================================
#  MÓDULO 4 — CÁLCULO DE SLA / UPTIME INTELIGENTE
# =============================================================================
def calcular_tiempo_real(intervalos: list) -> int:
    if not intervalos: return 0
    ivs = sorted(intervalos); total = 0
    cs, ce = ivs[0]
    for ns, ne in ivs[1:]:
        if ns <= ce: ce = max(ce, ne)
        else: total += ce - cs; cs, ce = ns, ne
    return total + (ce - cs)

def calcular_sla_host(problemas: list, ts_ini: int, ts_fin: int) -> dict:
    seg_total = max(1, ts_fin - ts_ini)
    ivs = {"disaster": [], "high": [], "total_sla": []}
    for p in problemas:
        sev = int(p.get("severity", 0))
        ini = max(int(p["clock"]), ts_ini)
        r_c = p.get("r_clock", "0")
        fin = min(int(r_c) if int(r_c) > 0 else ts_fin, ts_fin)
        if ini >= fin: continue
        if sev >= 5:
            ivs["disaster"].append((ini, fin)); ivs["total_sla"].append((ini, fin))
        elif sev == 4:
            ivs["high"].append((ini, fin)); ivs["total_sla"].append((ini, fin))
    seg_falla    = calcular_tiempo_real(ivs["total_sla"])
    seg_disaster = calcular_tiempo_real(ivs["disaster"])
    seg_high     = calcular_tiempo_real(ivs["high"])
    seg_limpio   = max(0, seg_total - seg_falla)
    return {
        "sla_pct"     : round((seg_limpio / seg_total) * 100, 2), # Reducido a 2 decimales limpios
        "seg_falla"   : seg_falla,
        "seg_disaster": seg_disaster,
        "seg_high"    : seg_high,
    }


# =============================================================================
#  MÓDULO 5 — RECOLECTOR DE DATOS POR HOST
# =============================================================================
def _clase_sev(s: str) -> str:
    sev = int(s)
    if sev >= 5: return "DISASTER"
    if sev == 4: return "HIGH"
    if sev == 3: return "AVERAGE"
    if sev == 2: return "WARNING"
    return "INFO"

def recolectar_datos_host(token: str, host: dict, ts_from: int, ts_till: int) -> dict:
    hid  = host["hostid"]
    hnom = host["name"]

    ifaces = zabbix_api("hostinterface.get", {"output": ["ip", "type"], "hostids": hid}, token).get("result", [])
    ip = ifaces[0]["ip"] if ifaces else "0.0.0.0"

    items = zabbix_api("item.get", {
        "hostids": hid, "output": ["itemid","key_","name","units","value_type"], "filter": {"status": 0},
    }, token).get("result", [])

    tpl_res = zabbix_api("host.get", {
        "hostids": hid, "output": ["hostid"], "selectParentTemplates": ["templateid","name"],
    }, token).get("result", [])
    tpls = tpl_res[0].get("parentTemplates", []) if tpl_res else []

    platform = clasificar_host(items, tpls)
    label    = PLAT_LABEL.get(platform, platform)
    metricas = despachar_metricas(platform, token, items, ts_from, ts_till)

    _OUT_EV   = ["name", "severity", "clock", "r_eventid", "acknowledged", "eventid"]
    _OUT_PROB = ["name", "severity", "clock", "r_clock", "r_eventid", "acknowledged", "eventid"]
    _OUT_TRIG = ["triggerid", "description", "severity", "value", "lastchange"]

    # ── FUENTE A ─ triggers ACTIVOS ──
    src_trig_activos = zabbix_api("trigger.get", {
        "hostids": hid, "output": _OUT_TRIG, "expandDescription": True, "filter": {"value": "1"},
    }, token).get("result", [])

    # ── FUENTE B ─ triggers que CAMBIARON DE ESTADO ──
    src_trig_periodo = zabbix_api("trigger.get", {
        "hostids": hid, "output": _OUT_TRIG, "expandDescription": True,
        "lastChangeSince": ts_from, "lastChangeTill": ts_till,
    }, token).get("result", [])

    _trig_map = {}
    for t in src_trig_activos + src_trig_periodo: _trig_map[t["triggerid"]] = t
    triggerids = list(_trig_map.keys())

    if not triggerids:
        _all_trigs = zabbix_api("trigger.get", {"hostids": hid, "output": _OUT_TRIG, "expandDescription": True}, token).get("result", [])
        for t in _all_trigs: _trig_map[t["triggerid"]] = t
        triggerids = list(_trig_map.keys())

    # ── FUENTE C & D ─ event.get ──
    src_ev_trigger = []
    if triggerids:
        src_ev_trigger = zabbix_api("event.get", {
            "objectids": triggerids, "source": 0, "object": 0, "value": 1,
            "time_from": ts_from, "time_till": ts_till, "output": _OUT_EV,
            "selectAcknowledges": "extend", "sortfield": "clock", "sortorder": "ASC",
        }, token).get("result", [])

    src_ev_host = zabbix_api("event.get", {
        "hostids": hid, "source": 0, "object": 0, "value": 1,
        "time_from": ts_from, "time_till": ts_till, "output": _OUT_EV,
        "selectAcknowledges": "extend", "sortfield": "clock", "sortorder": "ASC",
    }, token).get("result", [])

    # === FIX: RECUPERAR TIEMPOS DE RESOLUCIÓN (r_clock) DESDE event.get ===
    _all_events = src_ev_trigger + src_ev_host
    r_eventids = list({e["r_eventid"] for e in _all_events if e.get("r_eventid", "0") != "0"})
    
    if r_eventids:
        rec_map = {}
        chunk_size = 1000
        for i in range(0, len(r_eventids), chunk_size):
            chunk = r_eventids[i:i + chunk_size]
            try:
                rec_events = zabbix_api("event.get", {"eventids": chunk, "output": ["eventid", "clock"]}, token).get("result", [])
                for re in rec_events: rec_map[re["eventid"]] = re["clock"]
            except Exception: pass
                
        for e in _all_events:
            if e.get("r_eventid", "0") != "0": e["r_clock"] = rec_map.get(e["r_eventid"], e["clock"])
            else: e["r_clock"] = "0"
    else:
        for e in _all_events: e.setdefault("r_clock", "0")

    # ── FUENTE E & F ─ problem.get ──
    src_prob_trigger = []
    if triggerids:
        src_prob_trigger = zabbix_api("problem.get", {
            "objectids": triggerids, "output": _OUT_PROB, "selectAcknowledges": "extend",
            "sortfield": "eventid", "sortorder": "ASC",
        }, token).get("result", [])

    src_prob_host = zabbix_api("problem.get", {
        "hostids": hid, "output": _OUT_PROB, "selectAcknowledges": "extend",
        "sortfield": "eventid", "sortorder": "ASC",
    }, token).get("result", [])

    def _eid(p): return p.get("eventid") or f"{p.get('clock','0')}_{p.get('name','')}"

    vistos = set(); problemas = []
    _fuentes_evento = (_all_events + src_prob_trigger + src_prob_host)
    
    for p in _fuentes_evento:
        p_clock = int(p.get("clock", "0")); p_r_clock = int(p.get("r_clock", "0"))
        if p_clock > ts_till: continue
        if p_r_clock > 0 and p_r_clock < ts_from: continue
        eid = _eid(p)
        if eid not in vistos:
            vistos.add(eid); problemas.append(p)

    sla         = calcular_sla_host(problemas, ts_from, ts_till)
    incidencias = []
    intervenciones = []
    intervalos  = {"total": [], "crit": [], "high": [], "lev": []}

    for p in problemas:
        clase = _clase_sev(p["severity"])
        fi    = datetime.fromtimestamp(int(p["clock"]), tz=_TZ).strftime("%d/%m/%Y %H:%M")
        r_c   = p.get("r_clock", "0")
        ff    = (datetime.fromtimestamp(int(r_c), tz=_TZ).strftime("%d/%m/%Y %H:%M") if int(r_c) > 0 else "Activo")
        ini   = max(int(p["clock"]), ts_from)
        fin   = min(int(r_c) if int(r_c) > 0 else ts_till, ts_till)

        if ini < fin:
            intervalos["total"].append((ini, fin))
            if clase == "DISASTER": intervalos["crit"].append((ini, fin))
            elif clase == "HIGH":   intervalos["high"].append((ini, fin))
            else:                   intervalos["lev"].append((ini, fin))

        incidencias.append({
            "host": hnom, "plataforma": label, "f_inicio": fi, "f_fin": ff, "clase": clase,
            "sev_num": int(p["severity"]), "nombre": p["name"], "r_eventid": p.get("r_eventid", "0"),
        })

        if p.get("acknowledged") == "1" and p.get("acknowledges"):
            for ack in p["acknowledges"]:
                intervenciones.append({
                    "host": hnom, "plataforma": label, "problema": p["name"], "severidad": clase,
                    "f_atencion": datetime.fromtimestamp(int(ack["clock"]), tz=_TZ).strftime("%d/%m/%Y %H:%M"),
                    "usuario": ack.get("username", "NOC_Operator"), "accion": ack.get("message", "—"),
                })

    return {
        "host": hnom, "ip": ip, "platform": platform, "plataforma": label,
        "items_count": len(items), **metricas, "alertas": len(problemas),
        "incidencias": incidencias, "intervenciones": intervenciones, "intervalos": intervalos, "sla": sla,
    }


# =============================================================================
#  MÓDULO 6 — MENÚ CLI
# =============================================================================
def menu_periodo() -> tuple:
    OPTS = {"1": ("Últimos 7 días", 7), "2": ("Últimos 15 días", 15), "3": ("Últimos 30 días", 30), "4": ("Últimos 90 días", 90), "5": ("Rango personalizado", None)}
    dias_env = os.getenv("ZABBIX_DIAS", ""); ahora = _now()
    if dias_env.isdigit():
        d = int(dias_env); fin = ahora; ini = ahora - timedelta(days=d)
        print(f"✓ Período (env): últimos {d} días")
    else:
        print(); print("═"*64); print("  PERÍODO DEL REPORTE"); print("═"*64)
        for k, (lbl, _) in OPTS.items(): print(f"  {k}.  {lbl}")
        print("═"*64)
        while True:
            op = input("\n  Seleccione el período [1-5]: ").strip()
            if op in OPTS: break
            print("  Opción inválida.")
        if op == "5":
            while True:
                try: ini = _localize(datetime.strptime(input("  Fecha inicio (DD-MM-YYYY): ").strip(), "%d-%m-%Y")); break
                except ValueError: print("  Formato incorrecto.")
            while True:
                try:
                    fin = datetime.strptime(input("  Fecha fin   (DD-MM-YYYY): ").strip(), "%d-%m-%Y").replace(hour=23, minute=59, second=59)
                    fin = _localize(fin)
                    if fin > ini: break
                    print("  La fecha fin debe ser posterior.")
                except ValueError: print("  Formato incorrecto.")
        else: _, d = OPTS[op]; fin = ahora; ini = ahora - timedelta(days=d)
        print(f"\n  ✓ Período: {ini.strftime('%d-%m-%Y')} → {fin.strftime('%d-%m-%Y')}")
    return (int(ini.timestamp()), int(fin.timestamp()), ini.strftime("%d-%m-%Y %H:%M"), fin.strftime("%d-%m-%Y %H:%M"))

def menu_grupo(grupos: list) -> dict:
    nombre_env = os.getenv("ZABBIX_GROUP", "")
    if nombre_env:
        match = [g for g in grupos if g["name"].lower() == nombre_env.lower()]
        if not match: print(f"[ERROR] Grupo '{nombre_env}' no encontrado."); sys.exit(1)
        g = match[0]; print(f"✓ Grupo (env): '{g['name']}' (ID: {g['groupid']})"); return g
    print(); print("═"*64); print("  GRUPOS DE MONITOREO DISPONIBLES"); print("═"*64)
    for i, g in enumerate(grupos, 1): print(f"  {i:>3}.  {g['name']}")
    print("═"*64)
    while True:
        try:
            n = int(input(f"\n  Seleccione grupo [1-{len(grupos)}]: ").strip())
            if 1 <= n <= len(grupos): g = grupos[n-1]; break
            print(f"  Use 1-{len(grupos)}.")
        except ValueError: print("  Entrada inválida.")
    print(f"\n  ✓ Grupo: '{g['name']}' (ID: {g['groupid']})")
    return g

def menu_secciones() -> set:
    estado = {sid: True for sid, _ in SECCIONES}
    def _mostrar():
        print("\n  ┌─────────────────────────────────────────────────────────────┐")
        print("  │  SELECCIÓN DE SECCIONES DEL REPORTE                        │")
        print("  ├─────────────────────────────────────────────────────────────┤")
        for i, (sid, desc) in enumerate(SECCIONES, 1):
            marca = "✔" if estado[sid] else " "
            print(f"  │  {i}.  [{marca}]  {desc:<55}│")
        print("  ├─────────────────────────────────────────────────────────────┤")
        print("  │  Número → toggle  |  A → Todas  |  N → Ninguna  |  ENTER → OK │")
        print("  └─────────────────────────────────────────────────────────────┘")
    _mostrar()
    while True:
        ent = input("\n  Opción: ").strip().upper()
        if ent == "":
            sel = {sid for sid, _ in SECCIONES if estado[sid]}
            if sel: break
            print("  Seleccione al menos una sección.")
            continue
        if ent == "A":
            for sid, _ in SECCIONES: estado[sid] = True
            _mostrar(); continue
        if ent == "N":
            for sid, _ in SECCIONES: estado[sid] = False
            _mostrar(); continue
        try:
            n = int(ent)
            if 1 <= n <= len(SECCIONES):
                sid = SECCIONES[n-1][0]; estado[sid] = not estado[sid]; _mostrar()
            else: print(f"  Use 1-{len(SECCIONES)}, A o N.")
        except ValueError: print("  Entrada inválida.")
    print("\n  ✓ Secciones confirmadas:")
    for sid, desc in SECCIONES:
        if sid in sel: print(f"     [✔]  {desc.split('—')[0].strip()}")
    return sel


# =============================================================================
#  MÓDULO 7 — MOTOR PDF
# =============================================================================
class ReporteCanvas(canvas.Canvas):
    def __init__(self, *args, str_ini="", str_fin="", **kwargs):
        super().__init__(*args, **kwargs)
        self._str_ini = str_ini; self._str_fin = str_fin; self._paginas = []
    def showPage(self):
        self._paginas.append(dict(self.__dict__)); self._startPage()
    def save(self):
        total = len(self._paginas)
        for estado in self._paginas:
            self.__dict__.update(estado); self._encabezado(total); super().showPage()
        super().save()
    def _encabezado(self, total):
        self.saveState()
        if self._pageNumber == 1: self.restoreState(); return
        self.setFont("Helvetica-Bold", 8); self.setFillColor(C_PRIM)
        self.drawString(54, 755, "ITQ — INFORME EJECUTIVO DE PLATAFORMAS")
        self.setFont("Helvetica", 8); self.setFillColor(colors.HexColor("#555555"))
        self.drawRightString(558, 755, f"Período: {self._str_ini} al {self._str_fin}")
        self.setStrokeColor(C_PRIM); self.setLineWidth(1); self.line(54, 747, 558, 747)
        self.setStrokeColor(colors.HexColor("#CCCCCC")); self.setLineWidth(0.5)
        self.line(54, 45, 558, 45)
        self.setFont("Helvetica", 8); self.setFillColor(colors.HexColor("#777777"))
        self.drawRightString(558, 32, f"Página {self._pageNumber} de {total}")
        self.restoreState()

def canvas_factory(str_ini, str_fin):
    class _C(ReporteCanvas):
        def __init__(self, *a, **kw): super().__init__(*a, str_ini=str_ini, str_fin=str_fin, **kw)
    return _C

def estilos() -> dict:
    S = getSampleStyleSheet()
    S["Normal"].textColor = colors.HexColor("#222222"); S["Normal"].fontSize = 10; S["Normal"].leading = 14
    defs = {
        "titulo"   : dict(fontName="Helvetica-Bold", fontSize=26, leading=32, textColor=C_PRIM, alignment=1),
        "subtitulo": dict(fontName="Helvetica",      fontSize=14, leading=18, textColor=colors.HexColor("#555555"), alignment=1),
        "h1"       : dict(fontName="Helvetica-Bold", fontSize=17, leading=21, textColor=C_PRIM, spaceBefore=14, spaceAfter=7),
        "h2"       : dict(fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=C_SEC, spaceBefore=9, spaceAfter=5),
        "h3"       : dict(fontName="Helvetica-Bold", fontSize=9,  leading=12, textColor=C_PRIM, spaceBefore=6, spaceAfter=3),
        "th"       : dict(fontName="Helvetica-Bold", fontSize=9,  leading=12, textColor=colors.white, alignment=1),
        "td"       : dict(fontName="Helvetica",      fontSize=9,  leading=12, textColor=colors.HexColor("#222222")),
        "td_ok"    : dict(fontName="Helvetica-Bold", fontSize=9,  leading=12, textColor=C_OK),
        "td_warn"  : dict(fontName="Helvetica-Bold", fontSize=9,  leading=12, textColor=C_WARN),
        "td_crit"  : dict(fontName="Helvetica-Bold", fontSize=9,  leading=12, textColor=C_CRIT),
        "td_grave" : dict(fontName="Helvetica-Bold", fontSize=9,  leading=12, textColor=C_HIGH),
        "td_na"    : dict(fontName="Helvetica-Oblique", fontSize=9, leading=12, textColor=C_NA),
        "nota"     : dict(fontName="Helvetica-Oblique", fontSize=8, leading=11, textColor=colors.HexColor("#666666")),
    }
    st = {nombre: ParagraphStyle(f"itq_{nombre}", **kwargs) for nombre, kwargs in defs.items()}
    st["Normal"] = S["Normal"]
    return st


# =============================================================================
#  MÓDULO 8 — UTILIDADES PDF
# =============================================================================
def _fmt_val(v, dec=1, suf="%"): return "N/A" if v is None else f"{round(v, dec)}{suf}"
def _sc(v, st):
    if v is None: return st["td_na"]
    return st["td_crit"] if v >= 85 else (st["td_warn"] if v >= 70 else st["td_ok"])
def _color_barra(v): return C_CRIT if v >= 85 else (C_WARN if v >= 70 else C_OK)

def _empaquetar(pts, n=10):
    if not pts: return [(0, 0), (1, 0)]
    pts = sorted(pts, key=lambda x: x[0])
    if len(pts) <= n: return [(i, p[1]) for i, p in enumerate(pts)]
    s = len(pts) // n
    return [(i, pts[i*s][1]) for i in range(n)]

def _linechart(raw_a, raw_b, lab_a, lab_b, col_a, col_b):
    pts_a = _empaquetar(raw_a); pts_b = _empaquetar(raw_b)
    d = Drawing(504, 180)
    if not raw_a and not raw_b:
        d.add(String(170, 85, "Sin datos disponibles para el período", fontName="Helvetica-Oblique", fontSize=9, fillColor=colors.HexColor("#888888")))
        return d
    if len(pts_a) < 2: pts_a = [(0,0),(1,0)]
    if len(pts_b) < 2: pts_b = [(0,0),(1,0)]
    lp = LinePlot()
    lp.x = 40; lp.y = 45; lp.width = 420; lp.height = 110
    lp.data = [pts_a, pts_b]; lp.joinedLines = 1
    lp.lines[0].strokeColor = col_a; lp.lines[0].strokeWidth = 2
    lp.lines[1].strokeColor = col_b; lp.lines[1].strokeWidth = 2
    lp.yValueAxis.valueMin = 0; lp.yValueAxis.valueMax = 100; lp.yValueAxis.valueStep = 20
    lp.yValueAxis.labelTextFormat = "%g%%"; lp.yValueAxis.labels.fontName = "Helvetica"; lp.yValueAxis.labels.fontSize = 7
    lp.xValueAxis.visible = False
    d.add(lp)
    ry = lp.y + (80/100) * lp.height
    d.add(Line(lp.x, ry, lp.x + lp.width, ry, strokeColor=C_CRIT, strokeDashArray=[3,3], strokeWidth=0.8))
    d.add(String(lp.x + lp.width + 2, ry-3, "80%", fontName="Helvetica", fontSize=6, fillColor=C_CRIT))
    leg = Legend(); leg.x = 132; leg.y = 32; leg.dx = 10; leg.dy = 8
    leg.fontName = "Helvetica"; leg.fontSize = 8; leg.boxAnchor = "nw"
    leg.columnMaximum = 2; leg.deltax = 130; leg.colorNamePairs = [(col_a, lab_a), (col_b, lab_b)]
    d.add(leg)
    return d

def _chart_barras_h(hosts, key, color_hdr):
    top = sorted(hosts, key=lambda x: x.get(key) or 0, reverse=True)[:10]
    inv = list(reversed(top))
    d   = Drawing(504, 190)
    bc  = HorizontalBarChart()
    bc.x = 155; bc.y = 10; bc.width = 325; bc.height = 170
    bc.data = [tuple(round(r.get(key) or 0, 1) for r in inv)]
    bc.valueAxis.valueMin = 0; bc.valueAxis.valueMax = 100; bc.valueAxis.valueStep = 20
    bc.valueAxis.labels.fontName = "Helvetica"; bc.valueAxis.labels.fontSize = 7
    bc.valueAxis.labelTextFormat = "%g%%"
    bc.categoryAxis.categoryNames = [(r["host"][:21]+"…") if len(r["host"]) > 22 else r["host"] for r in inv]
    bc.categoryAxis.labels.fontName = "Helvetica"; bc.categoryAxis.labels.fontSize = 7
    bc.categoryAxis.labels.dx = -4; bc.categoryAxis.labels.textAnchor = "end"; bc.categoryAxis.tickLeft = 0
    bc.barSpacing = 2; bc.groupSpacing = 4; bc.bars[0].fillColor = color_hdr; bc.bars[0].strokeColor = None
    for i, row in enumerate(inv): bc.bars[0, i].fillColor = _color_barra(row.get(key) or 0)
    rx = bc.x + (80/100)*bc.width
    d.add(bc); d.add(Line(rx, bc.y, rx, bc.y+bc.height, strokeColor=C_CRIT, strokeDashArray=[3,3], strokeWidth=1))
    d.add(String(rx+2, bc.y+bc.height+2, "80%", fontName="Helvetica", fontSize=6, fillColor=C_CRIT))
    ly = 2
    for col, txt in [(C_OK,"<70%"),(C_WARN,"70-84%"),(C_CRIT,"≥85%")]:
        d.add(Rect(0, ly+56, 8, 8, fillColor=col, strokeColor=None))
        d.add(String(11, ly+56, txt, fontName="Helvetica", fontSize=6, fillColor=colors.HexColor("#444444")))
        ly += 14
    return d


# =============================================================================
#  MÓDULO 9 — GENERADORES DE SECCIONES DEL PDF
# =============================================================================

def gen_portada(st, group_name, str_ini, str_fin, secciones_activas):
    story = [Spacer(1, 90)]
    logo = Drawing(500, 60)
    logo.add(Rect(175, 0, 150, 52, fillColor=C_PRIM, strokeColor=None))
    logo.add(String(210, 18, "ITQ NOC", fontName="Helvetica-Bold", fontSize=20, fillColor=colors.white))
    story.extend([logo, Spacer(1, 40), Paragraph("INFORME EJECUTIVO DE PLATAFORMAS", st["titulo"]),
                  Spacer(1, 10), Paragraph(f"Cliente / Plataforma: {group_name}", st["subtitulo"]), Spacer(1, 160)])
    meta = [
        [Paragraph(f"<b>Fecha Generación:</b> {datetime.now().strftime('%d/%m/%Y %H:%M')}", st["td"])],
        [Paragraph(f"<b>Período Analizado:</b> {str_ini}  →  {str_fin}", st["td"])],
        [Paragraph("<b>Ecosistema:</b> Servidores, Nodos Críticos y Almacenamiento", st["td"])],
        [Paragraph("<b>Estado General NOC:</b> Operación y Control de Disponibilidad", st["td"])],
    ]
    t = Table(meta, colWidths=[320], hAlign="CENTER")
    t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),C_BG), ("PADDING",(0,0),(-1,-1),9), ("ALIGN",(0,0),(-1,-1),"CENTER"), ("LINEBEFORE",(0,0),(0,-1),3,C_SEC)]))
    story.extend([t, PageBreak(), Paragraph("Índice del Reporte", st["h1"]), Spacer(1, 8)])
    pag = 3; rows = []
    for sid in ORDEN_SECS:
        if sid not in secciones_activas: continue
        rows.append([Paragraph(INDICE_MAP.get(sid, sid), st["td"]), Paragraph(". "*85, st["td"]), Paragraph(f"<b>Pág. {pag}</b>", st["td"])])
        pag += 3 if sid == "indicadores" else 2 if sid in ("resumenes","hosts") else 1
    if rows:
        t2 = Table(rows, colWidths=[210, 230, 64])
        t2.setStyle(TableStyle([("FONTNAME",(0,0),(-1,-1),"Helvetica"), ("FONTSIZE",(0,0),(-1,-1),10), ("BOTTOMPADDING",(0,0),(-1,-1),8), ("TEXTCOLOR",(2,0),(2,-1),C_PRIM)]))
        story.append(t2)
    story.append(PageBreak())
    return story

def gen_resumenes(st, hosts_data, datos_globales, ts_ini, ts_fin, str_ini, str_fin):
    # FIX: Promedio exacto ponderado (evita que un problema en un equipo arrastre todo a 0%)
    if hosts_data:
        sla_global = round(sum(h["sla"]["sla_pct"] for h in hosts_data) / len(hosts_data), 2)
    else:
        sla_global = 100.0

    col_sla = C_OK if sla_global >= 99 else (C_WARN if sla_global >= 95 else C_CRIT)
    todas_inc = [r for h in hosts_data for r in h.get("incidencias", [])]
    tot_inc = len(todas_inc)
    n_crit = sum(1 for r in todas_inc if r["clase"] == "DISASTER")
    n_high = sum(1 for r in todas_inc if r["clase"] == "HIGH")
    hosts_riesgo = [h for h in hosts_data if (h.get("cpu") or 0) >= 85 or (h.get("ram") or 0) >= 85]

    story = [Paragraph("1. Sección Resúmenes", st["h1"]), Paragraph("Indicadores ejecutivos clave del período analizado.", st["Normal"]), Spacer(1, 14)]
    kpi_data = [(f"{sla_global}%", "SLA Global del Grupo", col_sla), (str(len(hosts_data)), "Hosts Activos", C_PRIM),
                (str(tot_inc), "Total Alertas", C_WARN if tot_inc > 0 else C_OK), (str(n_crit), "Eventos DISASTER", C_CRIT if n_crit > 0 else C_OK),
                (str(n_high), "Eventos HIGH", C_HIGH if n_high > 0 else C_OK), (str(len(hosts_riesgo)), "Hosts en Riesgo (>85%)", C_CRIT if hosts_riesgo else C_OK)]
    
    k_vals, k_lbls = [], []
    for val, lbl, col in kpi_data:
        k_vals.append(Paragraph(f"<b>{val}</b>", ParagraphStyle("kv", fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=col, alignment=1)))
        k_lbls.append(Paragraph(lbl, ParagraphStyle("kl", fontName="Helvetica", fontSize=7, leading=10, textColor=colors.HexColor("#666666"), alignment=1)))
    
    t_kpi = Table([k_vals, k_lbls], colWidths=[84]*6)
    t_kpi.setStyle(TableStyle([("BOX",(0,0),(-1,-1),0.5,colors.HexColor("#CCCCCC")), ("INNERGRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")),
                               ("BACKGROUND",(0,0),(-1,0),C_BG), ("BACKGROUND",(0,1),(-1,1),colors.white), ("PADDING",(0,0),(-1,-1),10), ("TOPPADDING",(0,0),(-1,0),14)]))
    story.extend([t_kpi, Spacer(1, 18), Paragraph("Disponibilidad Global del Período (SLA)", st["h2"])])

    d = Drawing(504, 38); bw = 420; filled = max(0, bw * (sla_global / 100))
    d.add(Rect(40, 8, bw, 22, fillColor=colors.HexColor("#EEEEEE"), strokeColor=colors.HexColor("#CCCCCC"), strokeWidth=0.5))
    if filled > 0: d.add(Rect(40, 8, filled, 22, fillColor=col_sla, strokeColor=None))
    d.add(String(40 + bw/2, 16, f"SLA: {sla_global}%", fontName="Helvetica-Bold", fontSize=9, fillColor=colors.white if filled > bw * 0.3 else colors.HexColor("#333333"), textAnchor="middle"))
    story.extend([d, Spacer(1, 14), Paragraph("Distribución de Alertas por Severidad", st["h2"])])

    conteo_sev = Counter(r["clase"] for r in todas_inc)
    if todas_inc:
        col_pie_all = [C_CRIT, C_HIGH, C_WARN, colors.HexColor("#FDD835"), C_OK]
        dat_pie_all = [conteo_sev.get(s, 0) for s in ORDEN_SEV]
        nz = [(i, dat_pie_all[i]) for i in range(len(ORDEN_SEV)) if dat_pie_all[i] > 0]
        dat_pie = [v for _, v in nz]; col_pie = [col_pie_all[i] for i, _ in nz]
        etq_pie = [f"{round((dat_pie[j]/tot_inc)*100, 1)}%" if (dat_pie[j]/tot_inc)>=0.01 else "" for j in range(len(dat_pie))]
        
        d2 = Drawing(504, 230); pie = Pie(); pie.x=155; pie.y=35; pie.width=175; pie.height=175
        pie.data = dat_pie; pie.labels = etq_pie; pie.startAngle=90; pie.direction="clockwise"; pie.sideLabels=True; pie.sideLabelsOffset=0.05
        for j, col in enumerate(col_pie): pie.slices[j].fillColor=col; pie.slices[j].strokeColor=colors.white; pie.slices[j].strokeWidth=0.8; pie.slices[j].labelRadius=1.25; pie.slices[j].fontSize=7; pie.slices[j].fontName="Helvetica"
        d2.add(pie)
        leg = Legend(); leg.x=350; leg.y=195; leg.dx=10; leg.dy=10; leg.fontName="Helvetica"; leg.fontSize=8; leg.boxAnchor="nw"; leg.columnMaximum=5; leg.deltay=18
        leg.colorNamePairs = [(col_pie_all[i], f"{ORDEN_SEV[i]} ({conteo_sev.get(ORDEN_SEV[i], 0)})") for i in range(len(ORDEN_SEV))]
        d2.add(leg); story.append(d2)

    filas_sev = [[Paragraph(h, st["th"]) for h in ["Severidad","Cantidad","% del Total"]]]
    for sev in ORDEN_SEV:
        cnt = conteo_sev.get(sev, 0); pct = round((cnt/tot_inc)*100, 1) if tot_inc else 0
        filas_sev.append([Paragraph(f"<b>{sev}</b>", st[SEV_COLOR_KEY.get(sev, "td")]), Paragraph(str(cnt), st["td"]), Paragraph(f"{pct}%", st["td"])])
    filas_sev.append([Paragraph("<b>TOTAL</b>", st["td"]), Paragraph(f"<b>{tot_inc}</b>", st["td"]), Paragraph("<b>100%</b>", st["td"])])
    t_sev = Table(filas_sev, colWidths=[210, 160, 134])
    t_sev.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("BACKGROUND",(0,-1),(-1,-1),C_BG), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),7), ("ALIGN",(1,1),(-1,-1),"CENTER")]))
    story.extend([t_sev, Spacer(1, 18), Paragraph("Inventario por Plataforma", st["h2"])])

    totales = {}
    for h in hosts_data:
        p = h["plataforma"]
        if p not in totales: totales[p] = {"hosts": 0, "items": 0, "alertas": 0}
        totales[p]["hosts"] += 1; totales[p]["items"] += h.get("items_count", 0); totales[p]["alertas"] += h.get("alertas", 0)
    
    filas_inv = [[Paragraph(h, st["th"]) for h in ["Plataforma","Hosts","Elementos","Alertas"]]]
    for plat, v in sorted(totales.items()):
        filas_inv.append([Paragraph(plat, st["td"]), Paragraph(str(v["hosts"]), st["td"]), Paragraph(str(v["items"]), st["td"]), Paragraph(str(v["alertas"]), st["td"])])
    filas_inv.append([Paragraph("<b>TOTAL</b>", st["td"]), Paragraph(f"<b>{sum(v['hosts'] for v in totales.values())}</b>", st["td"]),
                      Paragraph(f"<b>{sum(v['items'] for v in totales.values())}</b>", st["td"]), Paragraph(f"<b>{sum(v['alertas'] for v in totales.values())}</b>", st["td"])])
    t_inv = Table(filas_inv, colWidths=[160, 100, 130, 114])
    t_inv.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("BACKGROUND",(0,-1),(-1,-1),C_BG), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),7), ("ALIGN",(1,1),(-1,-1),"CENTER")]))
    story.extend([t_inv, PageBreak()])
    return story

def gen_indicadores(st, hosts_data):
    todos = hosts_data; solo_so = [h for h in hosts_data if h["platform"] != "F5"]
    story = [Paragraph("2. Indicadores — Almacenamiento y Performance", st["h1"]), Paragraph("Top 10 de hosts con mayor consumo promedio. Los valores N/A indican que la métrica no aplica para esa plataforma.", st["Normal"]), Spacer(1, 10)]

    for key, lbl, col in [("cpu","CPU",C_PRIM), ("ram","RAM",C_SEC)]:
        story.extend([Paragraph(f"Top 10 — Mayor Consumo de {lbl}", st["h2"]), _chart_barras_h(todos, key, col), Spacer(1, 6)])
        rows = [[Paragraph(h, st["th"]) for h in ["#","Host","Plataforma",f"Prom. {lbl}"]]]
        for pos, h in enumerate(sorted(todos, key=lambda x: x.get(key) or 0, reverse=True)[:10], 1):
            v = h.get(key); rows.append([Paragraph(f"<b>{pos}</b>", st["td"]), Paragraph(h["host"], st["td"]), Paragraph(h["plataforma"], st["td"]), Paragraph(f"<b>{_fmt_val(v)}</b>", _sc(v, st))])
        t = Table(rows, colWidths=[28, 225, 130, 121])
        t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),col), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),6), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("ALIGN",(0,0),(0,-1),"CENTER"), ("ALIGN",(3,1),(3,-1),"CENTER")]))
        story.extend([t, PageBreak()])

    story.extend([Paragraph("2. Indicadores — Almacenamiento y Performance (cont.)", st["h1"]), Paragraph("Top 10 — Mayor Ocupación de Almacenamiento (Linux/Windows)", st["h2"])])
    col_dsk = colors.HexColor("#5C6BC0")
    if solo_so:
        story.extend([_chart_barras_h(solo_so, "disk", col_dsk), Spacer(1, 6)])
        rows2 = [[Paragraph(h, st["th"]) for h in ["#","Host","Plataforma","Prom. Disco"]]]
        for pos, h in enumerate(sorted(solo_so, key=lambda x: x.get("disk") or 0, reverse=True)[:10], 1):
            v = h.get("disk"); rows2.append([Paragraph(f"<b>{pos}</b>", st["td"]), Paragraph(h["host"], st["td"]), Paragraph(h["plataforma"], st["td"]), Paragraph(f"<b>{_fmt_val(v)}</b>", _sc(v, st))])
        t2 = Table(rows2, colWidths=[28, 225, 130, 121])
        t2.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),col_dsk), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),6), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("ALIGN",(0,0),(0,-1),"CENTER"), ("ALIGN",(3,1),(3,-1),"CENTER")]))
        story.append(t2)
    else: story.append(Paragraph("No hay hosts Linux/Windows con datos de almacenamiento.", st["Normal"]))

    story.extend([Spacer(1, 16), Paragraph("Performance Histórica — Evolución CPU y RAM por Plataforma", st["h2"])])
    series = {p: {"cpu": [], "ram": []} for p in ["Linux","Windows","F5","SNMP"]}
    for h in hosts_data:
        if h["platform"] in series:
            series[h["platform"]]["cpu"].extend(h.get("cpu_pts", [])); series[h["platform"]]["ram"].extend(h.get("ram_pts", []))

    for plat, col_cpu, col_ram, lbl in [("Linux", C_PRIM, C_SEC, "Linux"), ("Windows", C_WIN_CPU, C_WIN_RAM, "Windows"), ("F5", C_F5_CPU, C_F5_RAM, "F5 Big-IP")]:
        if series[plat]["cpu"] or series[plat]["ram"]:
            story.extend([Paragraph(f"Entorno {lbl}", st["h3"]), _linechart(series[plat]["cpu"], series[plat]["ram"], f"CPU {lbl}", f"RAM {lbl}", col_cpu, col_ram), Spacer(1, 10)])
    story.append(PageBreak())
    return story

def gen_componentes(st, hosts_data):
    so = [h for h in hosts_data if h["platform"] != "F5"]; f5 = [h for h in hosts_data if h["platform"] == "F5"]
    story = [Paragraph("3. Detalle De Componentes", st["h1"]), Paragraph("Desglose estadístico de recursos por tipo de componente y plataforma.", st["Normal"]), Spacer(1, 14)]

    if so:
        story.append(Paragraph("Servidores y Dispositivos de Red (Linux / Windows / SNMP)", st["h2"]))
        plat_stats = {}
        for h in so:
            p = h["plataforma"]
            if p not in plat_stats: plat_stats[p] = {"cpu": [], "ram": [], "disk": [], "alertas": 0, "hosts": 0}
            if h.get("cpu") is not None: plat_stats[p]["cpu"].append(h["cpu"])
            if h.get("ram") is not None: plat_stats[p]["ram"].append(h["ram"])
            if h.get("disk") is not None: plat_stats[p]["disk"].append(h["disk"])
            plat_stats[p]["alertas"] += h.get("alertas", 0); plat_stats[p]["hosts"] += 1

        rows_plat = [[Paragraph(h, st["th"]) for h in ["Componente","Hosts","CPU Prom","RAM Prom","Disco Prom","Total Alertas"]]]
        for plat, v in sorted(plat_stats.items()):
            avg_cpu  = round(sum(v["cpu"])  / len(v["cpu"]),  1) if v["cpu"]  else None
            avg_ram  = round(sum(v["ram"])  / len(v["ram"]),  1) if v["ram"]  else None
            avg_disk = round(sum(v["disk"]) / len(v["disk"]), 1) if v["disk"] else None
            rows_plat.append([Paragraph(plat, st["td"]), Paragraph(str(v["hosts"]), st["td"]), Paragraph(_fmt_val(avg_cpu), _sc(avg_cpu, st)), Paragraph(_fmt_val(avg_ram), _sc(avg_ram, st)), Paragraph(_fmt_val(avg_disk), _sc(avg_disk, st)), Paragraph(str(v["alertas"]), st["td"])])
        
        # FIX FORMATO
        t = Table(rows_plat, colWidths=[140, 50, 65, 65, 75, 109])
        t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),7), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("ALIGN",(1,1),(-1,-1),"CENTER")]))
        story.extend([t, Spacer(1, 20)])

    if f5:
        story.append(Paragraph("Dispositivos F5 Big-IP", st["h2"]))
        cpu_vals = [h["cpu"] for h in f5 if h.get("cpu") is not None]; ram_vals = [h["ram"] for h in f5 if h.get("ram") is not None]
        conn_vals = [h["connections"] for h in f5 if h.get("connections") is not None]; tput_vals = [h["throughput"] for h in f5 if h.get("throughput") is not None]
        avg_cpu = round(sum(cpu_vals)/len(cpu_vals),1) if cpu_vals else None; avg_ram = round(sum(ram_vals)/len(ram_vals),1) if ram_vals else None
        avg_conn = round(sum(conn_vals)/len(conn_vals),0) if conn_vals else None; avg_tput = round(sum(tput_vals)/len(tput_vals),0) if tput_vals else None

        resumen_f5 = [
            [Paragraph(h, st["th"]) for h in ["Métrica","Promedio del Grupo","Mín","Máx"]],
            [Paragraph("CPU (%)", st["td"]), Paragraph(_fmt_val(avg_cpu), _sc(avg_cpu, st)), Paragraph(_fmt_val(min(cpu_vals) if cpu_vals else None), st["td"]), Paragraph(_fmt_val(max(cpu_vals) if cpu_vals else None), st["td"])],
            [Paragraph("RAM (%)", st["td"]), Paragraph(_fmt_val(avg_ram), _sc(avg_ram, st)), Paragraph(_fmt_val(min(ram_vals) if ram_vals else None), st["td"]), Paragraph(_fmt_val(max(ram_vals) if ram_vals else None), st["td"])],
            [Paragraph("Conexiones", st["td"]), Paragraph(_fmt_val(avg_conn, suf=""), st["td"]), Paragraph(_fmt_val(min(conn_vals) if conn_vals else None, suf=""), st["td"]), Paragraph(_fmt_val(max(conn_vals) if conn_vals else None, suf=""), st["td"])],
            [Paragraph("Throughput (Bps)", st["td"]), Paragraph(_fmt_val(avg_tput, suf=""), st["td"]), Paragraph(_fmt_val(min(tput_vals) if tput_vals else None, suf=""), st["td"]), Paragraph(_fmt_val(max(tput_vals) if tput_vals else None, suf=""), st["td"])],
        ]
        t_f5 = Table(resumen_f5, colWidths=[150, 150, 100, 104])
        t_f5.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),7), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("ALIGN",(1,1),(-1,-1),"CENTER")]))
        story.extend([t_f5, Spacer(1, 10), Paragraph("<b>OIDs F5:</b> CPU (1.3.6.1.4.1.3375.2.1.1.2.1.44) | RAM usada (.45) | RAM total (.107) | Conexiones (.8) | Throughput (.6)", st["nota"])])

    story.append(PageBreak())
    return story

def gen_hosts(st, hosts_data):
    story = [Paragraph("4. Detalle De Hosts", st["h1"]), Paragraph("Estado individual de cada host: métricas de recursos, disponibilidad real (SLA) y cantidad de eventos del período.", st["Normal"]), Spacer(1, 12)]
    so = [h for h in hosts_data if h["platform"] != "F5"]; f5 = [h for h in hosts_data if h["platform"] == "F5"]

    for grupo, titulo in [(so, "Servidores y Dispositivos de Red"), (f5, "Dispositivos F5 Big-IP")]:
        if not grupo: continue
        story.append(Paragraph(titulo, st["h2"]))
        if grupo is so:
            cab = [[Paragraph(h, st["th"]) for h in ["Host","IP","Plataforma","CPU Avg","RAM Avg","Disco","SLA","Alertas"]]]
            for h in grupo:
                pct = h["sla"]["sla_pct"]
                sst = "td_ok" if pct >= 99 else ("td_warn" if pct >= 95 else "td_crit")
                cab.append([Paragraph(h["host"], st["td"]), Paragraph(h["ip"], st["td"]), Paragraph(h["plataforma"], st["td"]),
                            Paragraph(f"<b>{_fmt_val(h.get('cpu'))}</b>", _sc(h.get("cpu"), st)), Paragraph(f"<b>{_fmt_val(h.get('ram'))}</b>", _sc(h.get("ram"), st)),
                            Paragraph(f"<b>{_fmt_val(h.get('disk'))}</b>", _sc(h.get("disk"), st)), Paragraph(f"<b>{pct}%</b>", st[sst]), Paragraph(str(h["alertas"]), st["td"])])
            
            # FIX FORMATO
            t = Table(cab, colWidths=[100, 75, 85, 45, 45, 50, 50, 54])
        else:
            cab = [[Paragraph(h, st["th"]) for h in ["Host","IP","CPU Avg","RAM Avg","Disco","Conex.","Throughput","SLA","Alertas"]]]
            for h in grupo:
                na = h.get("metricas_na", set()); pct = h["sla"]["sla_pct"]
                sst = "td_ok" if pct >= 99 else ("td_warn" if pct >= 95 else "td_crit")
                cab.append([Paragraph(h["host"], st["td"]), Paragraph(h["ip"], st["td"]),
                            Paragraph(f"<b>{_fmt_val(h.get('cpu'))}</b>", _sc(h.get("cpu"), st)), Paragraph(f"<b>{_fmt_val(h.get('ram'))}</b>", _sc(h.get("ram"), st)),
                            Paragraph("N/A" if "disk" in na else _fmt_val(h.get("disk")), st["td_na"] if "disk" in na else _sc(h.get("disk"), st)),
                            Paragraph("N/A" if h.get("connections") is None else str(h["connections"]), st["td"]), Paragraph("N/A" if h.get("throughput") is None else str(h["throughput"]), st["td"]),
                            Paragraph(f"<b>{pct}%</b>", st[sst]), Paragraph(str(h["alertas"]), st["td"])])
            
            # FIX FORMATO
            t = Table(cab, colWidths=[90, 70, 45, 45, 40, 50, 60, 50, 54])
        
        t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),5), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("ALIGN",(2 if grupo is f5 else 3,1),(-1,-1),"CENTER"), ("FONTSIZE",(0,1),(-1,-1),8)]))
        story.extend([t, Spacer(1, 16)])

    story.append(PageBreak())
    return story

def gen_incidencias(st, hosts_data, max_filas=200):
    todas = [r for h in hosts_data for r in h.get("incidencias", [])]
    relevantes = sorted(todas, key=lambda x: (-x["sev_num"], x["f_inicio"]))

    story = [Paragraph("5. Detalle Incidencias", st["h1"]), Paragraph("Registro de todos los eventos del período (severidad 0-5: INFO, WARNING, AVERAGE, HIGH, DISASTER), ordenados por criticidad. Estado basado en r_eventid de la API.", st["Normal"]), Spacer(1, 10)]

    if not relevantes:
        story.extend([Paragraph("No se registraron incidencias en el período analizado.", st["Normal"]), PageBreak()]); return story

    story.extend([Paragraph(f"Total de incidencias relevantes: <b>{len(relevantes)}</b> (mostrando {min(len(relevantes), max_filas)} de {len(relevantes)})", st["Normal"]), Spacer(1, 8)])

    cab = [[Paragraph(h, st["th"]) for h in ["Fecha Inicio","Host","Descripción del Problema","Severidad","Estado"]]]
    for r in relevantes[:max_filas]:
        r_eid = r.get("r_eventid", "0"); estado = "Resuelto" if (r_eid and r_eid != "0") else "<b>ACTIVO</b>"
        desc = r["nombre"][:85] + ("…" if len(r["nombre"]) > 85 else "")
        cab.append([Paragraph(r["f_inicio"], st["td"]), Paragraph(r["host"], st["td"]), Paragraph(desc, st["td"]), Paragraph(f"<b>{r['clase']}</b>", st[SEV_COLOR_KEY.get(r["clase"], "td")]), Paragraph(estado, st["td"])])

    # FIX: RESUELTO PALABRA ROTA (Aumentamos de 43 a 55 para "Estado" reduciendo descripción)
    t = Table(cab, colWidths=[78, 95, 218, 58, 55])
    t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),5), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("VALIGN",(0,0),(-1,-1),"MIDDLE"), ("ALIGN",(3,1),(4,-1),"CENTER"), ("FONTSIZE",(0,1),(-1,-1),8)]))
    story.append(t)
    if len(relevantes) > max_filas: story.extend([Spacer(1, 5), Paragraph(f"* Se muestran los primeros {max_filas} eventos de {len(relevantes)} totales.", st["nota"])])
    story.append(PageBreak())
    return story

def gen_intervenciones(st, hosts_data, max_filas=60):
    todas_int = sorted([r for h in hosts_data for r in h.get("intervenciones", [])], key=lambda x: x["f_atencion"], reverse=True)
    story = [Paragraph("6. Detalle De Intervenciones", st["h1"]), Paragraph("Registro de las intervenciones realizadas por el equipo NOC durante el período: acknowledgments, comentarios y acciones de gestión sobre las alertas.", st["Normal"]), Spacer(1, 10)]

    if not todas_int:
        story.extend([Paragraph("No se registraron intervenciones (acknowledgments) en el período.", st["Normal"]), PageBreak()]); return story

    story.extend([Paragraph(f"Total de intervenciones registradas: <b>{len(todas_int)}</b>", st["Normal"]), Spacer(1, 8)])

    cab = [[Paragraph(h, st["th"]) for h in ["Fecha Atención","Host","Problema","Severidad","Operador NOC","Acción / Comentario"]]]
    for r in todas_int[:max_filas]:
        accion = r["accion"][:70] + ("…" if len(r["accion"]) > 70 else "")
        prob   = r["problema"][:55] + ("…" if len(r["problema"]) > 55 else "")
        cab.append([Paragraph(r["f_atencion"], st["td"]), Paragraph(r["host"], st["td"]), Paragraph(prob, st["td"]), Paragraph(f"<b>{r.get('severidad','')}</b>", st[SEV_COLOR_KEY.get(r.get("severidad",""), "td")]), Paragraph(r["usuario"], st["td"]), Paragraph(accion, st["td"])])

    # FIX FORMATO
    t = Table(cab, colWidths=[75, 80, 115, 55, 80, 99])
    t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),5), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("VALIGN",(0,0),(-1,-1),"MIDDLE"), ("ALIGN",(3,1),(3,-1),"CENTER"), ("FONTSIZE",(0,1),(-1,-1),8)]))
    story.append(t)
    if len(todas_int) > max_filas: story.extend([Spacer(1, 5), Paragraph(f"* Se muestran las {max_filas} intervenciones más recientes de {len(todas_int)} totales.", st["nota"])])
    story.append(PageBreak())
    return story

def gen_recomendaciones(st, hosts_data, ts_ini, ts_fin):
    recomendaciones = []
    for h in hosts_data:
        nom = h["host"]; plat = h["plataforma"]; cpu = h.get("cpu"); ram = h.get("ram"); disk = h.get("disk")
        sla = h["sla"]["sla_pct"]; n_alrt = h.get("alertas", 0); n_crit = sum(1 for r in h.get("incidencias",[]) if r["clase"] == "DISASTER")
        if cpu is not None and cpu >= 85.0: recomendaciones.append(("CRÍTICA", nom, plat, f"CPU promedio {round(cpu,1)}% — supera el umbral crítico.", "Revisar procesos, escalar recursos o balancear carga."))
        if ram is not None and ram >= 85.0: recomendaciones.append(("CRÍTICA", nom, plat, f"RAM promedio {round(ram,1)}% — supera el umbral crítico.", "Analizar consumo de memoria o aumentar capacidad."))
        if disk is not None and disk >= 85.0: recomendaciones.append(("ALTA", nom, plat, f"Almacenamiento al {round(disk,1)}% — riesgo de llenado.", "Liberar espacio, archivar logs o ampliar capacidad."))
        if sla < 99.0: recomendaciones.append(("ALTA", nom, plat, f"SLA de disponibilidad en {sla}% — por debajo del objetivo.", "Revisar eventos críticos. Implementar plan de mejora."))
        if n_alrt >= 10: recomendaciones.append(("MEDIA", nom, plat, f"{n_alrt} alertas registradas — frecuencia elevada.", "Revisar umbrales, identificar causa raíz y ajustar configuración."))
        if n_crit > 0 and len(h.get("intervenciones",[])) == 0: recomendaciones.append(("ALTA", nom, plat, f"{n_crit} evento(s) DISASTER sin intervención NOC.", "Verificar protocolo de respuesta a incidentes."))
        if h["platform"] == "F5" and cpu == 0.0 and ram == 0.0: recomendaciones.append(("MEDIA", nom, plat, "No se detectaron métricas SNMP en este F5.", "Verificar comunidad SNMP y template Zabbix."))

    PRIO_ORD = {"CRÍTICA": 0, "ALTA": 1, "MEDIA": 2}; recomendaciones.sort(key=lambda x: PRIO_ORD.get(x[0], 9))
    story = [Paragraph("7. Recomendaciones", st["h1"]), Paragraph("Acciones sugeridas automáticamente basadas en el análisis de métricas, disponibilidad y comportamiento de alertas del período.", st["Normal"]), Spacer(1, 12)]

    if not recomendaciones:
        d = Drawing(504, 60)
        d.add(Rect(0, 5, 504, 50, fillColor=colors.HexColor("#E8F5E9"), strokeColor=C_OK, strokeWidth=1, rx=4))
        d.add(String(252, 26, "✔  Sin hallazgos críticos — La plataforma opera dentro de parámetros normales.", fontName="Helvetica-Bold", fontSize=10, fillColor=C_OK, textAnchor="middle"))
        story.extend([d, PageBreak()]); return story

    conteo_prio = Counter(r[0] for r in recomendaciones)
    resumen = [[Paragraph(h, st["th"]) for h in ["Prioridad","Cantidad","Descripción"]],
               [Paragraph("<b>CRÍTICA</b>", st["td_crit"]), Paragraph(str(conteo_prio.get("CRÍTICA",0)), st["td"]), Paragraph("Requiere acción inmediata — impacto directo en producción.", st["td"])],
               [Paragraph("<b>ALTA</b>", st["td_grave"]), Paragraph(str(conteo_prio.get("ALTA",0)), st["td"]), Paragraph("Debe planificarse en el corto plazo — riesgo de degradación.", st["td"])],
               [Paragraph("<b>MEDIA</b>", st["td_warn"]), Paragraph(str(conteo_prio.get("MEDIA",0)), st["td"]), Paragraph("Mejoras preventivas — reducen probabilidad de incidentes futuros.", st["td"])]]
    t_res = Table(resumen, colWidths=[70, 70, 364])
    t_res.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),7), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("ALIGN",(1,1),(1,-1),"CENTER")]))
    story.extend([t_res, Spacer(1, 16), Paragraph("Listado Detallado de Recomendaciones", st["h2"])])

    cab = [[Paragraph(h, st["th"]) for h in ["Prior.","Host","Plataforma","Hallazgo","Acción Sugerida"]]]
    PRIO_ST = {"CRÍTICA": "td_crit", "ALTA": "td_grave", "MEDIA": "td_warn"}
    for prio, nom, plat, hallazgo, accion in recomendaciones:
        cab.append([Paragraph(f"<b>{prio}</b>", st[PRIO_ST.get(prio, "td")]), Paragraph(nom[:28] + ("…" if len(nom)>28 else ""), st["td"]), Paragraph(plat[:22] + ("…" if len(plat)>22 else ""), st["td"]), Paragraph(hallazgo[:80] + ("…" if len(hallazgo)>80 else ""), st["td"]), Paragraph(accion[:90] + ("…" if len(accion)>90 else ""), st["td"])])

    # FIX FORMATO
    t = Table(cab, colWidths=[50, 95, 75, 135, 149])
    t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),5), ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_BG]), ("VALIGN",(0,0),(-1,-1),"MIDDLE"), ("ALIGN",(0,1),(0,-1),"CENTER"), ("FONTSIZE",(0,1),(-1,-1),8)]))
    story.extend([t, PageBreak()])
    return story

def gen_tendencia_alertas(st, hosts_data, ts_ini, ts_fin):
    todas = [r for h in hosts_data for r in h.get("incidencias", [])]
    dia_ini = datetime.fromtimestamp(ts_ini).replace(hour=0, minute=0, second=0, microsecond=0)
    dia_fin = datetime.fromtimestamp(ts_fin).replace(hour=0, minute=0, second=0, microsecond=0)
    dias = [dia_ini + timedelta(days=i) for i in range((dia_fin - dia_ini).days + 1)]
    SEVS_GRAF = ["DISASTER", "HIGH", "AVERAGE", "WARNING"]
    COL_SEVS  = [C_CRIT, C_HIGH, C_WARN, colors.HexColor("#FDD835")]
    conteo = {s: defaultdict(int) for s in SEVS_GRAF}

    for r in todas:
        if r["clase"] not in SEVS_GRAF: continue
        try:
            dt = datetime.strptime(r["f_inicio"], "%d/%m/%Y %H:%M").replace(hour=0, minute=0, second=0, microsecond=0)
            conteo[r["clase"]][dt] += 1
        except Exception: pass

    story = [Paragraph("5b. Tendencia de Alertas", st["h1"]), Paragraph("Evolución diaria de eventos por severidad durante el período analizado.", st["Normal"]), Spacer(1, 12)]

    if not any(conteo[s] for s in SEVS_GRAF):
        story.extend([Paragraph("No se registraron eventos con fecha válida en el período.", st["Normal"]), PageBreak()]); return story

    story.append(Paragraph("Evolución Diaria de Eventos por Severidad", st["h2"]))
    lp_data = [[(i, conteo[sev].get(dias[i], 0)) for i in range(len(dias))] for sev in SEVS_GRAF]
    y_max = max(5, max((conteo[s].get(d, 0) for s in SEVS_GRAF for d in dias), default=0) + 1)
    
    d_graf = Drawing(504, 200); lp = LinePlot(); lp.x = 45; lp.y = 45; lp.width = 420; lp.height = 130
    lp.data = lp_data; lp.joinedLines = 1
    for i, col in enumerate(COL_SEVS): lp.lines[i].strokeColor=col; lp.lines[i].strokeWidth=2; lp.lines[i].symbol=None
    lp.yValueAxis.valueMin=0; lp.yValueAxis.valueMax=y_max; lp.yValueAxis.valueStep=max(1, y_max//5); lp.yValueAxis.labels.fontName="Helvetica"; lp.yValueAxis.labels.fontSize=7
    lp.xValueAxis.valueMin=0; lp.xValueAxis.valueMax=max(len(dias)-1, 1); lp.xValueAxis.valueStep=max(1, len(dias)//7)
    lp.xValueAxis.labels.fontName="Helvetica"; lp.xValueAxis.labels.fontSize=6; lp.xValueAxis.labels.angle=45
    lp.xValueAxis.labelTextFormat = lambda v: (dias[int(round(v))].strftime("%d/%m") if 0 <= int(round(v)) < len(dias) else "")
    d_graf.add(lp)
    leg = Legend(); leg.x=90; leg.y=14; leg.dx=10; leg.dy=8; leg.fontName="Helvetica"; leg.fontSize=8; leg.boxAnchor="nw"; leg.columnMaximum=4; leg.deltax=90
    leg.colorNamePairs = [(COL_SEVS[i], SEVS_GRAF[i]) for i in range(len(SEVS_GRAF))]
    d_graf.add(leg); story.extend([d_graf, Spacer(1, 14), Paragraph("Resumen de Alertas por Día", st["h2"])])

    cab_tab = [[Paragraph("Fecha", st["th"])] + [Paragraph(f"<b>{s}</b>", st["th"]) for s in SEVS_GRAF] + [Paragraph("TOTAL", st["th"])]]
    totales_sev = {s: 0 for s in SEVS_GRAF}
    for dia in dias:
        fila_counts = [conteo[s].get(dia, 0) for s in SEVS_GRAF]
        total_dia = sum(fila_counts)
        if total_dia == 0: continue
        fila = [Paragraph(dia.strftime("%d/%m/%Y"), st["td"])]
        for j, s in enumerate(SEVS_GRAF):
            cnt = fila_counts[j]; totales_sev[s] += cnt
            fila.append(Paragraph(f"<b>{cnt}</b>" if cnt > 0 else "0", st[SEV_COLOR_KEY.get(s, "td")] if cnt > 0 else st["td"]))
        fila.append(Paragraph(f"<b>{total_dia}</b>", st["td"])); cab_tab.append(fila)

    fila_tot = [Paragraph("<b>TOTAL</b>", st["td"])]
    for s in SEVS_GRAF:
        t = totales_sev[s]; fila_tot.append(Paragraph(f"<b>{t}</b>", st[SEV_COLOR_KEY.get(s, "td")] if t > 0 else st["td"]))
    fila_tot.append(Paragraph(f"<b>{sum(totales_sev.values())}</b>", st["td"])); cab_tab.append(fila_tot)

    if len(cab_tab) > 1:
        t_tab = Table(cab_tab, colWidths=[72, 72, 72, 72, 72, 144])
        t_tab.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),C_PRIM), ("BACKGROUND",(0,-1),(-1,-1),C_BG), ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#DDDDDD")), ("PADDING",(0,0),(-1,-1),6), ("ROWBACKGROUNDS",(0,1),(-1,-2),[colors.white, C_BG]), ("ALIGN",(1,1),(-1,-1),"CENTER")]))
        story.append(t_tab)
    
    total_x_dia = {d: sum(conteo[s].get(d, 0) for s in SEVS_GRAF) for d in dias}; pico_dia = max(total_x_dia, key=total_x_dia.get, default=None)
    if pico_dia and total_x_dia.get(pico_dia, 0) > 0:
        story.extend([Spacer(1, 10), Paragraph(f"⚠️  <b>Día pico de alertas:</b> {pico_dia.strftime('%d/%m/%Y')} con <b>{total_x_dia[pico_dia]}</b> eventos totales.", st["nota"])])

    story.append(PageBreak())
    return story


# =============================================================================
#  MÓDULO 10 — GENERADOR DE PDF
# =============================================================================
def generar_pdf(hosts_data, datos_globales, group_name, ts_ini, ts_fin, str_ini, str_fin, secciones_activas) -> str:
    st = estilos(); fecha = datetime.now().strftime("%Y%m%d_%H%M")
    nombre = f"ITQ_Reporte_{group_name.replace(' ','_')}_{fecha}.pdf"
    doc = SimpleDocTemplate(nombre, pagesize=letter, leftMargin=54, rightMargin=54, topMargin=70, bottomMargin=60)
    story = gen_portada(st, group_name, str_ini, str_fin, secciones_activas)

    GENERADORES = {
        "resumenes": lambda: gen_resumenes(st, hosts_data, datos_globales, ts_ini, ts_fin, str_ini, str_fin),
        "indicadores": lambda: gen_indicadores(st, hosts_data), "componentes": lambda: gen_componentes(st, hosts_data),
        "hosts": lambda: gen_hosts(st, hosts_data), "incidencias": lambda: gen_incidencias(st, hosts_data),
        "tendencia": lambda: gen_tendencia_alertas(st, hosts_data, ts_ini, ts_fin),
        "intervenciones": lambda: gen_intervenciones(st, hosts_data), "recomendaciones": lambda: gen_recomendaciones(st, hosts_data, ts_ini, ts_fin),
    }
    for sid in ORDEN_SECS:
        if sid in secciones_activas and sid in GENERADORES: story.extend(GENERADORES[sid]())

    doc.build(story, canvasmaker=canvas_factory(str_ini, str_fin))
    return nombre


# =============================================================================
#  MÓDULO 11 — ORQUESTADOR PRINCIPAL
# =============================================================================
def main():
    print(); print("═"*64); print("  ITQ — GENERADOR DE REPORTE EJECUTIVO ZABBIX  v3"); print("═"*64)
    print("\n  Conectando con Zabbix..."); token = api_login(); print("  ✓ Sesión iniciada.")
    ts_ini, ts_fin, str_ini, str_fin = menu_periodo()

    grupos = zabbix_api("hostgroup.get", {"output": ["groupid","name"], "sortfield": "name"}, token).get("result", [])
    if not grupos: print("[ERROR] No hay grupos en Zabbix."); sys.exit(1)
    grupo = menu_grupo(grupos); group_id = grupo["groupid"]; group_name = grupo["name"]
    secciones_activas = menu_secciones()

    print("\n  Obteniendo hosts del grupo...")
    todos = zabbix_api("host.get", {"output": ["hostid","name","status"], "groupids": group_id}, token).get("result", [])
    activos = [h for h in todos if h["status"] == "0"]
    if not activos: print("  [ADVERTENCIA] No hay hosts activos."); sys.exit(0)
    print(f"  ✓ {len(activos)} host(s) activo(s) encontrado(s).\n\n  Recolectando métricas (puede tardar varios minutos)...")

    hosts_data = []
    for i, host in enumerate(activos, 1):
        print(f"  [{i:>3}/{len(activos)}] {host['name']:<35}", end="", flush=True)
        try:
            d = recolectar_datos_host(token, host, ts_ini, ts_fin); hosts_data.append(d)
            print(f"{d['platform']:<8} CPU={_fmt_val(d.get('cpu'))}  RAM={_fmt_val(d.get('ram'))}  SLA={d['sla']['sla_pct']}%")
        except Exception as e: print(f"[ERROR: {e}]")

    if not hosts_data: print("[ERROR] Sin datos."); sys.exit(1)
    gi = {"total": [], "crit": [], "high": [], "lev": []}
    for h in hosts_data:
        for k in gi: gi[k].extend(h["intervalos"].get(k, []))

    print("\n  Generando PDF...")
    ruta = generar_pdf(hosts_data, gi, group_name, ts_ini, ts_fin, str_ini, str_fin, secciones_activas)
    print(f"\n{'═'*64}\n  ✓ Reporte generado: {ruta}\n{'═'*64}\n")

if __name__ == "__main__":
    main()
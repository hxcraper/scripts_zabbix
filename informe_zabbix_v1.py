#!/usr/bin/env python3
"""
=============================================================================
  MINISTERIO DE ENERGÍA — GENERADOR DE INFORME MENSUAL DE RENDIMIENTO & SLA
  VERSION: Filtrado por Tags de Zabbix (TIPO/S.O. = AP)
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
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.charts.legends import Legend

# =============================================================================
#  CONFIGURACIÓN GLOBAL Y COLORES INSTITUCIONALES
# =============================================================================
ZABBIX_URL = os.getenv("ZABBIX_URL",      "https://sim.itqlatam.com/api_jsonrpc.php")
USER       = os.getenv("ZABBIX_USER",     "enrique.burotto")
PASSWORD   = os.getenv("ZABBIX_PASSWORD", "oOB95904")

C_PRIM    = colors.HexColor("#1A365D")  # Azul Ejecutivo Oscuro
C_SEC     = colors.HexColor("#2B6CB0")  # Azul de Resaltado Informático
C_OK      = colors.HexColor("#2F855A")  # Verde Parámetro Óptimo
C_WARN    = colors.HexColor("#D69E2E")  # Amarillo Advertencia
C_CRIT    = colors.HexColor("#C53030")  # Rojo Crítico
C_BG      = colors.HexColor("#F7FAFC")  # Fondo Gris Claro
C_TEXT    = colors.HexColor("#2D3748")  # Gris Antracita

KEYS_WIN  = ["perf_counter", "wmi.", "service.info", "vm.memory.size"]
KEYS_AP   = ["ap-", "aruba", "cisco_wlan", "ruckus", "unifi", "access point", "wireless"]

# =============================================================================
#  MÓDULO 1 — API ZABBIX CLIENT
# =============================================================================
def zabbix_api(method: str, params: dict, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    payload = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    try:
        r = requests.post(ZABBIX_URL, headers=headers, json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        if "error" in data: return {"result": []}
        return data
    except Exception:
        return {"result": []}

def api_login() -> str:
    res = zabbix_api("user.login", {"username": USER, "password": PASSWORD})
    if "result" not in res or not res["result"]:
        print("[ERROR] Falló la autenticación con el servidor Zabbix.")
        sys.exit(1)
    return res["result"]

# =============================================================================
#  MÓDULO 2 — CLASIFICADOR MULTI-FAMILIA (Con filtro de Tags)
# =============================================================================
def clasificar_host(items: list, templates: list, host_name: str, tags: list) -> str:
    hname_lower = host_name.lower()
    
    # Filtro por Tags (Configurado para detectar TIPO: AP o S.O.: AP)
    for t in tags:
        if t.get("tag") in ["TIPO", "S.O."] and t.get("value") == "AP":
            return "AP"

    # Filtro legado por nombre
    if any(kw in hname_lower for kw in KEYS_AP):
        return "AP"
        
    for tpl in templates:
        tname = tpl.get("name", "").lower()
        if any(kw in tname for kw in KEYS_AP): return "AP"
        if "snmp" in tname and "windows" in tname: return "Windows SNMP"
        if "windows" in tname: return "Windows"
        if "linux" in tname: return "Linux"
        
    for it in items:
        k = it.get("key_", "").lower()
        if any(kw in k for kw in KEYS_WIN): return "Windows"
        if any(kw in k for kw in KEYS_AP): return "AP"
        
    if "snmp" in hname_lower: return "Windows SNMP"
    return "Linux"

# =============================================================================
#  MÓDULO 3 — RECOLECTOR DE HISTÓRICOS / MÉTRICAS
# =============================================================================
def _history_get(token, item_id, ts_from, ts_till):
    for hist_type in [0, 3]:
        vals = zabbix_api("history.get", {
            "output": "extend", "itemids": item_id,
            "time_from": ts_from, "time_till": ts_till,
            "history": hist_type, "sortfield": "clock", "sortorder": "ASC", "limit": 1000,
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
    return units == "%" or any(k in key for k in ["pused", "util", "utilization", "percent"])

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
        return cands[0]["itemid"] if cands else None
    if tipo == "DISK":
        cands = [i for i in items if "vfs.fs" in i["key_"].lower() or "disk" in i["key_"].lower() or "storage" in i["key_"].lower()]
        for c in cands:
            if _es_porcentaje(c): return c["itemid"]
        return cands[0]["itemid"] if cands else None
    if tipo == "PING":
        cands = [i for i in items if "icmpping" in i["key_"].lower() or "ping" in i["key_"].lower()]
        return cands[0]["itemid"] if cands else None
    return None

def generar_trazas_caida(problemas: list, ts_ini: int, ts_fin: int) -> tuple:
    trazas = []
    intervalos_downtime = []
    seg_total = max(1, ts_fin - ts_ini)
    
    for p in problemas:
        sev = int(p.get("severity", 0))
        pname = p.get("name", "").lower()
        es_caida = sev >= 4 or any(kw in pname for kw in ["down", "unreachable", "ping loss"])
        if not es_caida: continue
            
        ini = max(int(p["clock"]), ts_ini)
        r_c = p.get("r_clock", "0")
        fin = min(int(r_c) if int(r_c) > 0 else ts_fin, ts_fin)
        if ini >= fin: continue
            
        intervalos_downtime.append((ini, fin))
        trazas.append({
            "caida": datetime.fromtimestamp(ini).strftime("%d/%m/%Y %H:%M"),
            "retorno": datetime.fromtimestamp(fin).strftime("%d/%m/%Y %H:%M") if int(r_c) > 0 else "Sigue Caído",
            "duracion": round((fin - ini)/60, 2)
        })

    if not intervalos_downtime: return 100.0, trazas
    ivs = sorted(intervalos_downtime)
    total_down = 0
    cs, ce = ivs[0]
    for ns, ne in ivs[1:]:
        if ns <= ce: ce = max(ce, ne)
        else: total_down += ce - cs; cs, ce = ns, ne
    total_down += ce - cs
    return round((max(0, seg_total - total_down) / seg_total) * 100, 2), trazas

# =============================================================================
#  MÓDULO 4 — PROCESADOR DE DATOS INTEGRADOS
# =============================================================================
def recolectar_datos_host(token: str, host: dict, ts_from: int, ts_till: int) -> dict | None:
    hid, hnom = host["hostid"], host["name"]
    tags = host.get("tags", [])

    items = zabbix_api("item.get", {"hostids": hid, "output": ["itemid","key_","name","units"], "filter": {"status": 0}}, token).get("result", [])
    tpl_res = zabbix_api("host.get", {"hostids": hid, "output": ["hostid"], "selectParentTemplates": ["templateid","name"]}, token).get("result", [])
    tpls = tpl_res[0].get("parentTemplates", []) if tpl_res else []

    platform = clasificar_host(items, tpls, hnom, tags)
    if platform == "AP": return None

    ifaces = zabbix_api("hostinterface.get", {"output": ["ip"], "hostids": hid}, token).get("result", [])
    ip = ifaces[0]["ip"] if ifaces else "0.0.0.0"

    cpu_id, ram_id, dsk_id, ping_id = _mejor_item(items, "CPU"), _mejor_item(items, "RAM"), _mejor_item(items, "DISK"), _mejor_item(items, "PING")

    # Obtención de métricas de tendencia
    cpu_avg, cpu_pts = _trend(token, cpu_id, ts_from, ts_till)
    ram_avg, ram_pts = _trend(token, ram_id, ts_from, ts_till)
    dsk_avg, dsk_pts = _trend(token, dsk_id, ts_from, ts_till) if dsk_id else (0.0, [])
    ping_avg, _      = _trend(token, ping_id, ts_from, ts_till)
    
    # Obtención de detalle actual de discos
    disks_info = _obtener_detalle_discos(token, items)

    # Normalización de valores (0 a 100)
    cpu_avg = min(100.0, max(0.0, cpu_avg))
    ram_avg = min(100.0, max(0.0, ram_avg))
    dsk_avg = min(100.0, max(0.0, dsk_avg))

    # Procesamiento de eventos y problemas
    src_ev_host = zabbix_api("event.get", {
        "hostids": hid, "source": 0, "object": 0, "value": 1, "time_from": ts_from, "time_till": ts_till,
        "output": ["name", "severity", "clock", "r_eventid"], "sortfield": "clock", "sortorder": "ASC"
    }, token).get("result", [])

    r_eventids = list({e["r_eventid"] for e in src_ev_host if e.get("r_eventid", "0") != "0"})
    rec_map = {}
    if r_eventids:
        rec_events = zabbix_api("event.get", {"eventids": r_eventids, "output": ["eventid", "clock"]}, token).get("result", [])
        for re in rec_events: rec_map[re["eventid"]] = re["clock"]

    problemas = []
    for e in src_ev_host:
        e["r_clock"] = rec_map.get(e.get("r_eventid"), "0")
        problemas.append(e)

    uptime_real, trazas_ping = generar_trazas_caida(problemas, ts_from, ts_till)

    incidencias = []
    for p in problemas:
        fi = datetime.fromtimestamp(int(p["clock"])).strftime("%d/%m/%Y %H:%M")
        ff = datetime.fromtimestamp(int(p["r_clock"])).strftime("%d/%m/%Y %H:%M") if int(p["r_clock"]) > 0 else "Activo"
        sevs = {"0": "INFO", "1": "INFO", "2": "WARNING", "3": "AVERAGE", "4": "HIGH", "5": "DISASTER"}
        incidencias.append({
            "host": hnom, "f_inicio": fi, "f_fin": ff,
            "clase": sevs.get(p["severity"], "INFO"), "nombre": p["name"]
        })

    return {
        "host": hnom, "ip": ip, "platform": platform, "plataforma": f"Servidores {platform}",
        "cpu": cpu_avg, "ram": ram_avg, "disk": dsk_avg, "ping_ok": "OK" if ping_avg > 0 else "Falla",
        "cpu_pts": cpu_pts, "ram_pts": ram_pts, "disk_pts": dsk_pts, "alertas": len(problemas),
        "uptime": uptime_real, "trazas": trazas_ping, "incidencias": incidencias, "disks_info": disks_info
    }
def _obtener_detalle_discos(token, items):
    """Obtiene la ruta y el último valor registrado de los discos con filtros más flexibles."""
    disks = []
    
    # 1. Filtro más amplio: Buscamos cualquier cosa que tenga que ver con "vfs.fs" y "util" o "size"
    # Esto capturará la mayoría de las plantillas de Zabbix
    cands = [i for i in items if "vfs.fs" in i["key_"].lower() and ("util" in i["key_"].lower() or "size" in i["key_"].lower() or "pused" in i["key_"].lower())]
    
    # Si quieres ver si el script detecta discos, descomenta la siguiente línea:
    # print(f"    DEBUG: Discos encontrados: {[i['key_'] for i in cands]}")

    for c in cands:
        # Buscamos el último valor registrado
        vals = zabbix_api("history.get", {
            "output": ["value"], "itemids": c["itemid"],
            "history": 0, "sortfield": "clock", "sortorder": "DESC", "limit": 1
        }, token).get("result", [])
        
        if vals:
            # 2. Lógica mejorada para extraer la ruta
            nombre_item = c["name"]
            
            # Intento A: Si el nombre contiene "on" (formato estándar "Space utilization on /")
            if "on" in nombre_item:
                ruta = nombre_item.split("on")[-1].strip()
            # Intento B: Si el nombre es algo como "Disk / usage"
            elif "/" in nombre_item:
                ruta = "/" + nombre_item.split("/")[-1].strip()
            # Intento C: Si no encontramos patrón claro, usamos el nombre del ítem
            else:
                ruta = nombre_item
            
            disks.append({
                "ruta": ruta,
                "uso": round(float(vals[0]["value"]), 2)
            })
            
    # Si después de filtrar sigue vacío, intenta quitar el filtro y ver qué items tienes
    if not disks and cands:
        print(f"    [AVISO] Se encontraron ítems de disco pero no devolvieron datos históricos.")
        
    return disks

# =============================================================================
#  MÓDULO 5 — CANVAS DINÁMICO
# =============================================================================
class ReporteCanvasMinisterio(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._paginas = []
    def showPage(self):
        self._paginas.append(dict(self.__dict__)); self._startPage()
    def save(self):
        total = len(self._paginas)
        for estado in self._paginas:
            self.__dict__.update(estado); self._dibujar_estructura(total); super().showPage()
        super().save()
    def _dibujar_estructura(self, total):
        self.saveState()
        if self._pageNumber == 1: self.restoreState(); return
        self.setFont("Helvetica-Bold", 8); self.setFillColor(C_PRIM)
        self.drawString(54, 755, "MINISTERIO DE ENERGÍA — INFORME DE DISPONIBILIDAD Y RENDIMIENTO")
        self.setFont("Helvetica", 8); self.setFillColor(colors.HexColor("#718096"))
        self.drawRightString(558, 755, "Monitoreo Mensual de Infraestructura")
        self.setStrokeColor(C_PRIM); self.setLineWidth(1); self.line(54, 747, 558, 747)
        self.setStrokeColor(colors.HexColor("#E2E8F0")); self.setLineWidth(0.5); self.line(54, 45, 558, 45)
        self.setFont("Helvetica", 8); self.setFillColor(colors.HexColor("#718096"))
        self.drawString(54, 32, "ITQ Latam — Soluciones de Monitoreo SIM")
        self.drawRightString(558, 32, f"Página {self._pageNumber} de {total}")
        self.restoreState()

# =============================================================================
#  MÓDULO 6 — RENDERIZADO GRÁFICO
# =============================================================================
"""def _grafico_lineas_triple(pts_cpu, pts_ram, pts_disk):
    d = Drawing(504, 150)
    if not pts_cpu and not pts_ram and not pts_disk:
        d.add(String(160, 75, "Sin trazas históricas suficientes", fontName="Helvetica-Oblique", fontSize=9, fillColor=colors.HexColor("#A0AEC0")))
        return d
    lp = LinePlot()
    lp.x = 40; lp.y = 40; lp.width = 420; lp.height = 90
    lp.data = [
        pts_cpu if len(pts_cpu) >= 2 else [(0,0),(1,0)],
        pts_ram if len(pts_ram) >= 2 else [(0,0),(1,0)],
        pts_disk if len(pts_disk) >= 2 else [(0,0),(1,0)]
    ]
    lp.joinedLines = 1
    lp.lines[0].strokeColor = colors.HexColor("#2B6CB0")
    lp.lines[1].strokeColor = colors.HexColor("#805AD5")
    lp.lines[2].strokeColor = colors.HexColor("#DD6B20")
    for i in range(3): lp.lines[i].strokeWidth = 1.5
    lp.yValueAxis.valueMin = 0; lp.yValueAxis.valueMax = 100; lp.yValueAxis.valueStep = 20
    lp.yValueAxis.labelTextFormat = "%g%%"
    lp.xValueAxis.visible = False
    d.add(lp)
    leg = Legend()
    leg.x = 45; leg.y = 25; leg.dx = 10; leg.dy = 6; leg.fontSize = 8; leg.boxAnchor = "nw"
    leg.columnMaximum = 1; leg.deltax = 140
    leg.colorNamePairs = [
        (colors.HexColor("#2B6CB0"), "Tendencia CPU (%)"),
        (colors.HexColor("#805AD5"), "Tendencia RAM (%)"),
        (colors.HexColor("#DD6B20"), "Ocupación Discos (%)")
    ]
    d.add(leg)
    return d """

def preparar_estilos():
    S = getSampleStyleSheet()
    styles = {
        "m_titulo"   : dict(fontName="Helvetica-Bold", fontSize=26, leading=30, textColor=C_PRIM, alignment=1),
        "m_subtitulo": dict(fontName="Helvetica",      fontSize=12, leading=16, textColor=C_SEC, alignment=1),
        "m_h1"       : dict(fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=C_PRIM, spaceBefore=15, spaceAfter=8, keepWithNext=True),
        "m_h2"       : dict(fontName="Helvetica-Bold", fontSize=11, leading=15, textColor=C_SEC, spaceBefore=10, spaceAfter=5, keepWithNext=True),
        "m_th"       : dict(fontName="Helvetica-Bold", fontSize=8,  leading=10, textColor=colors.white, alignment=1),
        "m_td"       : dict(fontName="Helvetica",      fontSize=8.5,leading=12, textColor=C_TEXT),
        "m_td_c"     : dict(fontName="Helvetica",      fontSize=8.5,leading=12, textColor=C_TEXT, alignment=1),
        "m_td_bold"  : dict(fontName="Helvetica-Bold", fontSize=8.5,leading=12, textColor=C_TEXT, alignment=1)
    }
    for k, v in styles.items(): S.add(ParagraphStyle(k, **v))
    return S

# =============================================================================
#  MÓDULO 7 — COMPILADOR DEL INFORME
# =============================================================================
def generar_informe_pdf(hosts_data, nombre_grupo):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"Informe_Ministerio_Energia_{stamp}.pdf"
    doc = SimpleDocTemplate(filename, pagesize=letter, leftMargin=54, rightMargin=54, topMargin=54, bottomMargin=54)
    st = preparar_estilos()
    story = []

    story.append(Spacer(1, 120))
    story.append(Paragraph("MINISTERIO DE ENERGÍA", st["m_titulo"]))
    story.append(Spacer(1, 10))
    story.append(Paragraph("Informe Ejecutivo Mensual de Disponibilidad e Infraestructura de Red", st["m_subtitulo"]))
    story.append(Spacer(1, 15))
    story.append(Paragraph(f"Plataforma de Monitoreo SIM — Grupo: {nombre_grupo}", st["m_subtitulo"]))
    story.append(Spacer(1, 160))
    
    meta_box = [
        [Paragraph(f"<b>Fecha de Generación:</b> {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}", st["m_td"])],
        [Paragraph("<b>Periodo de Cobertura:</b> Últimos 30 Días Consecutivos", st["m_td"])],
        [Paragraph("<b>Filtros de Exclusión:</b> Access Points (AP) omitidos (por Nombre/Tag)", st["m_td"])],
        [Paragraph("<b>Origen de Datos:</b> API de Zabbix e Historial de Eventos Correlacionados", st["m_td"])]
    ]
    t_meta = Table(meta_box, colWidths=[420], hAlign="CENTER")
    t_meta.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,-1), C_BG),
        ("PADDING", (0,0), (-1,-1), 10),
        ("LINEBEFORE", (0,0), (0,-1), 4, C_PRIM),
        ("LINEBELOW", (0,0), (-1,-1), 0.5, colors.HexColor("#E2E8F0"))
    ]))
    story.extend([t_meta, PageBreak()])

    story.append(Paragraph("1. Top Alarmas por Servicio del Periodo", st["m_h1"]))
    story.append(Paragraph("Desglose cronológico de los eventos e incidentes detectados.", st["m_td"]))
    story.append(Spacer(1, 10))

    todas_alertas = []
    for h in hosts_data: todas_alertas.extend(h["incidencias"])
    
    if todas_alertas:
        rows_al = [[Paragraph(x, st["m_th"]) for x in ["Inicio", "Fin / Estado", "Host", "Alerta", "Severidad"]]]
        for al in todas_alertas[:20]:
            rows_al.append([
                Paragraph(al["f_inicio"], st["m_td_c"]),
                Paragraph(al["f_fin"], st["m_td_c"]),
                Paragraph(al["host"], st["m_td"]),
                Paragraph(al["nombre"][:55], st["m_td"]),
                Paragraph(f"<font color='{C_CRIT.hexval()}'><b>{al['clase']}</b></font>", st["m_td_c"])
            ])
        t_al = Table(rows_al, colWidths=[75, 75, 95, 185, 74])
        t_al.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), C_PRIM), ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#CBD5E0")), ("PADDING", (0,0), (-1,-1), 5)]))
        story.append(t_al)
    story.append(PageBreak())

    story.append(Paragraph("2. Disponibilidad de Equipos (SLA)", st["m_h1"]))
    rows_sla = [[Paragraph(x, st["m_th"]) for x in ["Nombre de Host", "IP", "Familia", "Status", "SLA %"]]]
    for h in hosts_data:
        c_sla = C_OK if h["uptime"] >= 99.0 else (C_WARN if h["uptime"] >= 95.0 else C_CRIT)
        rows_sla.append([
            Paragraph(h["host"], st["m_td"]),
            Paragraph(h["ip"], st["m_td_c"]),
            Paragraph(h["platform"], st["m_td_c"]),
            Paragraph(f"<font color='{C_OK.hexval()}'><b>{h['ping_ok']}</b></font>", st["m_td_c"]),
            Paragraph(f"<font color='{c_sla.hexval()}'><b>{h['uptime']}%</b></font>", st["m_td_bold"])
        ])
    t_sla = Table(rows_sla, colWidths=[144, 85, 110, 75, 90])
    t_sla.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), C_PRIM), ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#CBD5E0")), ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, C_BG]), ("PADDING", (0,0), (-1,-1), 6)]))
    story.extend([t_sla, PageBreak()])

    story.append(Paragraph("3. Rendimiento — CPU y RAM", st["m_h1"]))
    for cat in ["Windows", "Windows SNMP", "Linux"]:
        sub_hosts = [h for h in hosts_data if h["platform"] == cat]
        if not sub_hosts: continue
        story.append(Paragraph(f"Familia: {cat}", st["m_h2"]))
        rows_perf = [[Paragraph(x, st["m_th"]) for x in ["Servidor", "IP", "CPU", "RAM", "Estado"]]]
        for sh in sub_hosts:
            max_v = max(sh["cpu"], sh["ram"])
            est_txt = "Crítico" if max_v >= 85 else ("Advertencia" if max_v >= 70 else "Normal")
            c_est = C_CRIT if max_v >= 85 else (C_WARN if max_v >= 70 else C_OK)
            rows_perf.append([Paragraph(sh["host"], st["m_td"]), Paragraph(sh["ip"], st["m_td_c"]), Paragraph(f"{sh['cpu']}%", st["m_td_c"]), Paragraph(f"{sh['ram']}%", st["m_td_c"]), Paragraph(f"<font color='{c_est.hexval()}'><b>{est_txt}</b></font>", st["m_td_c"])])
        t_perf = Table(rows_perf, colWidths=[154, 85, 90, 90, 85])
        t_perf.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), C_SEC), ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#CBD5E0")), ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, C_BG]), ("PADDING", (0,0), (-1,-1), 5)]))
        story.extend([t_perf, Spacer(1, 12)])
    story.append(PageBreak())

    story.append(Paragraph("4. Estado de Discos (Actual)", st["m_h1"]))
    rows_ds = [[Paragraph(x, st["m_th"]) for x in ["Servidor", "Ruta", "Uso Actual %", "Libre %"]]]
    
    for h in hosts_data:
        for d in h.get("disks_info", []):
            c_ds = C_CRIT if d["uso"] >= 90 else (C_WARN if d["uso"] >= 75 else C_OK)
            rows_ds.append([
                Paragraph(h["host"], st["m_td"]), 
                Paragraph(d["ruta"], st["m_td_c"]), 
                Paragraph(f"<font color='{c_ds.hexval()}'><b>{d['uso']}%</b></font>", st["m_td_c"]), 
                Paragraph(f"{round(100 - d['uso'], 2)}%", st["m_td_c"])
            ])
            
    t_ds = Table(rows_ds, colWidths=[150, 100, 120, 100]) # Ajusta anchos según necesidad
    t_ds.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), C_PRIM), 
        ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#CBD5E0")), 
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, C_BG]), 
        ("PADDING", (0,0), (-1,-1), 6)
    ]))
    story.append(t_ds)
    story.append(PageBreak())

    #story.append(Paragraph("5. Gráficos de Tendencias", st["m_h1"]))
    #for h in hosts_data[:6]:
    #    story.append(Paragraph(f"<b>Host:</b> {h['host']}", st["m_h2"]))
    #    story.extend([_grafico_lineas_triple(h["cpu_pts"], h["ram_pts"], h["disk_pts"]), Spacer(1, 10)])
    #story.append(PageBreak())

    story.append(Paragraph("6. Observaciones y Tickets", st["m_h1"]))
    rows_tickets = [[Paragraph(x, st["m_th"]) for x in ["Fecha", "Host", "Evento", "Estado"]]]
    for h in hosts_data:
        for tz in h["trazas"]:
            rows_tickets.append([Paragraph(tz["caida"], st["m_td_c"]), Paragraph(h["host"], st["m_td"]), Paragraph(f"Revisión de conectividad: {tz['duracion']} min.", st["m_td"]), Paragraph("<font color='green'><b>CERRADO</b></font>", st["m_td_c"])])
    t_tk = Table(rows_tickets[:15], colWidths=[85, 100, 219, 100])
    t_tk.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), C_PRIM), ("GRID", (0,0), (-1,-1), 0.5, colors.HexColor("#CBD5E0")), ("PADDING", (0,0), (-1,-1), 6)]))
    story.append(t_tk)

    doc.build(story, canvasmaker=ReporteCanvasMinisterio)
    print(f"\n  ✓ Reporte generado: {filename}")

# =============================================================================
#  EJECUCIÓN DEL FLUJO PRINCIPAL
# =============================================================================
if __name__ == "__main__":
    token = api_login()
    fin_dt = datetime.now()
    ini_dt = fin_dt - timedelta(days=30)
    ts_ini = int(ini_dt.timestamp())
    ts_fin = int(fin_dt.timestamp())

    grupos = zabbix_api("hostgroup.get", {"output": ["groupid", "name"], "sortfield": "name"}, token).get("result", [])
    
    print("\n  Grupos de Monitoreo Disponibles:")
    for i, g in enumerate(grupos, 1): print(f"  {i}. {g['name']}")
    
    try:
        sel = int(input("\n  Seleccione el ID del grupo: "))
        grupo_seleccionado = grupos[sel-1]
    except (IndexError, ValueError):
        print("[ERROR] Selección inválida."); sys.exit(1)
    
    # Se añade "selectTags": "extend" para obtener los tags del host
    todos_hosts = zabbix_api("host.get", {
        "output": ["hostid","name","status"], 
        "selectTags": "extend", 
        "groupids": grupo_seleccionado["groupid"]
    }, token).get("result", [])
    
    activos = [h for h in todos_hosts if h["status"] == "0"]
    
    hosts_data = []
    print(f"\n  Analizando {len(activos)} dispositivos...")
    for host in activos:
        try:
            data = recolectar_datos_host(token, host, ts_ini, ts_fin)
            if data is None: continue
            hosts_data.append(data)
            print(f"  ✓ {data['host']:<30} [{data['platform']}]")
        except Exception as e:
            print(f"  [ALERTA ERROR] {host['name']}: {e}")

    if hosts_data:
        generar_informe_pdf(hosts_data, grupo_seleccionado["name"])
#!/usr/bin/env python3
"""
Script: zabbix_export_triggers.py
Descripción: Extrae todos los TRIGGERS de un Template Group de Zabbix seleccionado
             interactivamente. Descubre grupos y templates dinámicamente desde la API,
             muestra una tabla formateada en consola y exporta a CSV compatible con Excel.
"""

import requests
import json
import sys
import csv
from datetime import datetime


# ============================================================
# CONFIGURACIÓN
# ============================================================
ZABBIX_URL = "https://sim.itqlatam.com/"
API_TOKEN  = "a0f5ff2dc4daccaeed3a866c66e495c9"
# ============================================================

API_ENDPOINT = f"{ZABBIX_URL.rstrip('/')}/api_jsonrpc.php"

SEVERITY_MAP = {
    "0": "Not classified",
    "1": "Information",
    "2": "Warning",
    "3": "Average",
    "4": "High",
    "5": "Disaster",
}

STATUS_MAP = {
    "0": "Enabled",
    "1": "Disabled",
}


# ============================================================
# CAPA DE COMUNICACIÓN
# ============================================================

def zabbix_request(method: str, params: dict):
    """Realiza una llamada a la API JSON-RPC de Zabbix y retorna el resultado."""
    headers = {
        "Content-Type": "application/json-rpc",
        "Authorization": f"Bearer {API_TOKEN}",
    }
    payload = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    try:
        response = requests.post(
            API_ENDPOINT, headers=headers,
            data=json.dumps(payload), timeout=45
        )
        response.raise_for_status()
        data = response.json()
        if "error" in data:
            print(f"[ERROR API] {data['error'].get('message')} — {data['error'].get('data')}")
            sys.exit(1)
        return data["result"]
    except requests.exceptions.ConnectionError:
        print(f"[ERROR CONEXIÓN] No se pudo conectar a {API_ENDPOINT}.")
        sys.exit(1)
    except requests.exceptions.Timeout:
        print("[ERROR CONEXIÓN] La petición superó el tiempo de espera (timeout).")
        sys.exit(1)
    except requests.exceptions.HTTPError as e:
        print(f"[ERROR HTTP] {e}")
        sys.exit(1)
    except Exception as e:
        print(f"[ERROR INESPERADO] {e}")
        sys.exit(1)


# ============================================================
# UTILIDADES Y MAPEOS
# ============================================================

def get_severity(priority: str) -> str:
    return SEVERITY_MAP.get(str(priority), f"Desconocido ({priority})")


def get_status(status: str) -> str:
    return STATUS_MAP.get(str(status), f"Desconocido ({status})")


def get_description(nombre: str) -> str:
    """Retorna un análisis descriptivo basado en el nombre técnico del trigger."""
    n = str(nombre).lower()

    if "device has been restarted" in n:
        return "El tiempo de actividad (uptime) del equipo es menor a 10 minutos. Indica un reinicio reciente (por corte de energía, reinicio programado o kernel panic)."
    elif "unavailable by icmp ping" in n:
        return "El dispositivo está completamente caído o incomunicado. No responde a ninguna solicitud de ping estructurada desde Zabbix."
    elif "snmp unavailable" in n or "no snmp data collection" in n:
        return "El dispositivo responde a ping, pero el servicio SNMP no contesta. Puede depender de credenciales erróneas, bloqueo de ACLs o saturación del proceso."
    elif "intermittent connectivity detected" in n:
        return "Zabbix detecta fluctuaciones en la red. El equipo responde de manera intermitente a las ráfagas consecutivas de pruebas de ping."
    elif "system name has changed" in n:
        return "El nombre del sistema (hostname) configurado en el equipo cambió respecto al último registro. Útil para auditoría de cambios en la red."
    elif "device has been replaced" in n:
        return "Cambió el número de serie o identificador interno del hardware. Gatilla cuando se reemplaza físicamente un equipo por falla o cambio de chasis."
    elif "high icmp response time" in n or "high icmp ping response time" in n:
        return "La latencia de respuesta de la red superó el umbral seguro. Indica lentitud severa en el enlace de comunicación o congestión en la ruta."
    elif "high icmp packet loss" in n or "high icmp ping loss" in n:
        return "Se están perdiendo paquetes de datos en el camino sin llegar a una caída total. Síntoma de saturación de enlaces o errores en interfaces físicas."
    elif "high icmp jitter" in n:
        return "Existe una alta variabilidad en los tiempos de entrega de paquetes (fluctuación de latencia). Afecta la estabilidad de VPNs y enrutamiento dinámico."
    elif "very high cpu utilization" in n:
        return "El procesador superó el umbral crítico de peligro. El equipo está bajo estrés extremo y puede degradar gravemente el tráfico o la seguridad."
    elif "high cpu utilization" in n:
        return "El uso del procesador superó el umbral preventivo de advertencia. Requiere revisión temprana para evitar saturaciones futuras."
    elif "very high memory utilization" in n:
        return "La RAM superó el límite crítico. En Fortinet esto puede gatillar el 'Conserve Mode', obligando al hardware a descartar tareas de inspección avanzada."
    elif "high memory utilization" in n:
        return "La memoria RAM superó el límite preventivo de advertencia. El equipo está cerca de agotar su memoria de trabajo."
    elif "very high disk utilization" in n or "free disk space is too low" in n:
        return "El almacenamiento interno llegó a un nivel crítico de saturación. Riesgo inminente de detención de servicios o pérdida de logs locales."
    elif "high disk utilization" in n or "free disk space is low" in n:
        return "El almacenamiento interno superó el umbral de advertencia. El espacio asignado para logs, firmas o imágenes de firmware se está agotando."
    elif "end of active support has been reached" in n:
        return "El fin del soporte activo por parte de Fortinet ha expirado. El fabricante ya no liberará actualizaciones menores ni nuevas características de firmware."
    elif "end of active support is near" in n:
        return "El soporte activo del fabricante está por terminar. Prontamente dejará de recibir actualizaciones de firmware con nuevas funciones operativas."
    elif "end of life has been reached" in n:
        return "El ciclo de vida del producto llegó a su fin definitivo (EOL). El hardware ya no recibe parches de seguridad para vulnerabilidades críticas ni soporte técnico."
    elif "end of life is near" in n:
        return "El ciclo de vida del producto está por finalizar (EOL). Se debe planificar la renovación tecnológica del hardware a corto o mediano plazo."
    elif "raid not healthy" in n:
        return "El arreglo de discos duros (RAID) donde se centralizan los logs está degradado o falló. Requiere reemplazo físico urgente para evitar pérdida de datos."
    elif "raid disk count changed" in n:
        return "El número de discos duros activos en el arreglo varió (usualmente indica que un disco físico falló y se desconectó de la controladora)."
    elif "log backlog is growing" in n:
        return "La fila de logs entrantes acumulados en memoria está creciendo. El FortiAnalyzer recibe más eventos de los que su velocidad de escritura puede procesar."
    elif "log ingestion is higher than indexing rate" in n:
        return "La tasa de logs recibidos supera la capacidad del FortiAnalyzer para ordenarlos en la base de datos de búsqueda rápida, retrasando consultas históricas."
    elif "log lag time is high" in n:
        return "Existe un desfase notable entre el momento en que ocurre un evento en el firewall y su registro final. Alertas en tiempo real podrían llegar retrasadas."

    return "Métrica estándar de monitoreo operativo para la infraestructura de red Fortinet."


def truncate(text: str, max_len: int) -> str:
    """Trunca un texto y agrega '…' si supera el ancho máximo."""
    text = str(text)
    return text if len(text) <= max_len else text[: max_len - 1] + "…"


# ============================================================
# DESCUBRIMIENTO DINÁMICO — Template Groups y Templates
# ============================================================

def get_all_template_groups() -> list:
    """
    Consulta todos los Template Groups disponibles en Zabbix.
    Retorna lista de dicts con 'groupid' y 'name', ordenada alfabéticamente.
    """
    return zabbix_request("templategroup.get", {
        "output": ["groupid", "name"],
        "sortfield": "name",
    })


def select_template_group(groups: list) -> dict:
    """
    Muestra la lista numerada de Template Groups y permite al usuario
    seleccionar uno por número o escribiendo el nombre directamente.
    Retorna el grupo seleccionado como dict {'groupid': ..., 'name': ...}.
    """
    print("\n  Template Groups disponibles en Zabbix:\n")
    for i, g in enumerate(groups, start=1):
        print(f"    [{i}] {g['name']}")

    print()
    while True:
        entrada = input("  Seleccione un grupo (número o nombre): ").strip()

        if entrada.isdigit():
            idx = int(entrada) - 1
            if 0 <= idx < len(groups):
                return groups[idx]
            print(f"  [AVISO] Número fuera de rango. Ingrese entre 1 y {len(groups)}.")
            continue

        matches = [g for g in groups if g["name"].upper() == entrada.upper()]
        if matches:
            return matches[0]

        print(f"  [AVISO] No se encontró el grupo '{entrada}'. Intente nuevamente.")


def get_templates_by_group(group_id: str) -> dict:
    """
    Obtiene todos los templates del Template Group indicado.
    Retorna un dict {templateid: nombre_template}.
    """
    result = zabbix_request("template.get", {
        "output": ["templateid", "name"],
        "groupids": [group_id],
        "sortfield": "name",
    })
    return {t["templateid"]: t["name"] for t in result}


# ============================================================
# EXTRACCIÓN DE TRIGGERS
# ============================================================

def get_triggers_by_template(templates: dict) -> dict:
    """
    Consulta trigger.get por cada plantilla individualmente
    para garantizar la agrupación correcta en el resultado.
    """
    triggers_by_template = {}
    for tid, tname in templates.items():
        trig_list = zabbix_request("trigger.get", {
            "templateids": [tid],
            "output": ["triggerid", "description", "priority", "status", "expression", "opdata"],
            "selectFunctions": "extend",
            "sortfield": "description",
        })
        triggers_by_template[tname] = trig_list
    return triggers_by_template


# ============================================================
# VISUALIZACIÓN EN CONSOLA
# ============================================================

def print_table(triggers_by_template: dict):
    """Imprime los triggers agrupados por plantilla en una tabla formateada."""
    SEP      = "=" * 180
    W_SEVER  = 15
    W_STATUS =  9
    W_NAME   = 40
    W_DESC   = 45
    W_OPDATA = 22
    W_EXPR   = 35

    for template_name, triggers in triggers_by_template.items():
        print(SEP)
        print(f"  PLANTILLA: {template_name}  ({len(triggers)} triggers)")
        print(SEP)

        if not triggers:
            print("  (Sin triggers)\n")
            continue

        print(
            f"  {'SEVERIDAD':<{W_SEVER}} | "
            f"{'STATUS':<{W_STATUS}} | "
            f"{'NOMBRE DEL TRIGGER':<{W_NAME}} | "
            f"{'DESCRIPCIÓN OPERATIVA':<{W_DESC}} | "
            f"{'OPERATIONAL DATA':<{W_OPDATA}} | "
            f"EXPRESIÓN"
        )
        print("  " + "-" * (W_SEVER + W_STATUS + W_NAME + W_DESC + W_OPDATA + W_EXPR + 20))

        for t in triggers:
            severity = get_severity(t["priority"])
            status   = get_status(t["status"])
            name     = truncate(t.get("description", ""), W_NAME)
            desc     = truncate(get_description(t.get("description", "")), W_DESC)
            opdata   = truncate(t.get("opdata", ""), W_OPDATA)
            expr     = truncate(t.get("expression", ""), W_EXPR)

            print(
                f"  {severity:<{W_SEVER}} | "
                f"{status:<{W_STATUS}} | "
                f"{name:<{W_NAME}} | "
                f"{desc:<{W_DESC}} | "
                f"{opdata:<{W_OPDATA}} | "
                f"{expr}"
            )

        print()


# ============================================================
# EXPORTACIÓN CSV
# ============================================================

def export_csv(triggers_by_template: dict, filepath: str):
    """Exporta todos los triggers a CSV con codificación UTF-8-SIG compatible con Excel."""
    fieldnames = [
        "Plantilla", "Nombre", "Descripción",
        "Severidad", "Status", "Operational Data", "Expresión"
    ]

    with open(filepath, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        for template_name, triggers in triggers_by_template.items():
            for t in triggers:
                writer.writerow({
                    "Plantilla":        template_name,
                    "Nombre":           t.get("description", ""),
                    "Descripción":      get_description(t.get("description", "")),
                    "Severidad":        get_severity(t["priority"]),
                    "Status":           get_status(t["status"]),
                    "Operational Data": t.get("opdata", ""),
                    "Expresión":        t.get("expression", ""),
                })

    print(f"  Archivo CSV generado correctamente: {filepath}")


# ============================================================
# ESTADÍSTICAS FINALES
# ============================================================

def print_stats(group_name: str, triggers_by_template: dict):
    """Imprime un resumen estadístico de la extracción."""
    SEP = "=" * 180

    all_triggers = [t for lst in triggers_by_template.values() for t in lst]
    total = len(all_triggers)

    severity_counts = {label: 0 for label in SEVERITY_MAP.values()}
    for t in all_triggers:
        label = get_severity(t["priority"])
        severity_counts[label] = severity_counts.get(label, 0) + 1

    enabled  = sum(1 for t in all_triggers if str(t.get("status", "0")) == "0")
    disabled = sum(1 for t in all_triggers if str(t.get("status", "0")) == "1")

    print(SEP)
    print("  ESTADÍSTICAS FINALES")
    print(SEP)
    print(f"  Grupo analizado       : {group_name}")
    print(f"  Templates encontrados : {len(triggers_by_template)}")
    print(f"  Total de triggers     : {total}")
    print()
    print("  Distribución por severidad:")
    for sev in ["Disaster", "High", "Average", "Warning", "Information", "Not classified"]:
        count = severity_counts.get(sev, 0)
        bar   = "█" * count
        print(f"    {sev:<16} : {count:>4}  {bar}")
    print()
    print(f"  Habilitados           : {enabled}")
    print(f"  Deshabilitados        : {disabled}")
    print(SEP)


# ============================================================
# MAIN
# ============================================================

def main():
    SEP = "=" * 180
    print(SEP)
    print("  ZABBIX — Extracción Dinámica de Triggers por Template Group")
    print(f"  Fecha : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(SEP)

    # 1. Listar y seleccionar Template Group
    print("\n[1/4] Consultando Template Groups disponibles en Zabbix...")
    groups = get_all_template_groups()

    if not groups:
        print("[ERROR] No se encontraron Template Groups en la instancia de Zabbix.")
        sys.exit(1)

    selected_group = select_template_group(groups)
    group_name     = selected_group["name"]
    group_id       = selected_group["groupid"]

    group_name_safe = group_name.replace(" ", "_").replace("/", "-")
    csv_output = f"triggers_{group_name_safe}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

    print(f"\n  Grupo seleccionado: {group_name}\n")

    # 2. Descubrir templates del grupo
    print("[2/4] Descubriendo templates del grupo...")
    templates = get_templates_by_group(group_id)

    if not templates:
        print(f"[AVISO] No se encontraron templates en el grupo '{group_name}'.")
        sys.exit(0)

    print(f"  Templates encontrados ({len(templates)}):")
    for tname in templates.values():
        print(f"    • {tname}")

    # 3. Extraer triggers por plantilla
    print(f"\n[3/4] Extrayendo triggers de {len(templates)} template(s)...")
    triggers_by_template = get_triggers_by_template(templates)
    total = sum(len(v) for v in triggers_by_template.values())
    print(f"  {total} trigger(s) encontrado(s) en total.")

    # 4. Mostrar tabla en consola
    print("\n[4/4] Mostrando resultados...\n")
    print_table(triggers_by_template)

    # Exportar CSV
    export_csv(triggers_by_template, csv_output)

    # Estadísticas finales
    print_stats(group_name, triggers_by_template)


if __name__ == "__main__":
    main()
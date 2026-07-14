#!/usr/bin/env python3
"""
Script: zabbix_enable_cpu_memory.py
Descripción: Busca y habilita todos los items de CPU y Memory en los hosts
             del grupo "BANCO ESTADO" usando la API de Zabbix 7.4.

Uso:
    python zabbix_enable_cpu_memory.py

Requisitos:
    pip install requests

Variables de configuración (editar en la sección CONFIG):
    ZABBIX_URL   - URL base de tu servidor Zabbix (sin trailing slash)
    API_TOKEN    - Token de API generado en Zabbix (Administration > Users > API tokens)
    GROUP_NAME   - Nombre del grupo de hosts a procesar
"""

import requests
import json
import sys
from datetime import datetime

# ============================================================
# CONFIGURACIÓN - Ajusta estos valores a tu entorno
# ============================================================
ZABBIX_URL = "https://sim.itqlatam.com/"   # Ej: https://zabbix.miempresa.cl
API_TOKEN  = "a0f5ff2dc4daccaeed3a866c66e495c9"                 # Token de API de Zabbix
GROUP_NAME = "BANCO ESTADO"                      # Nombre exacto del grupo de hosts

# Palabras clave para detectar items de CPU (en minúsculas, se aplica case-insensitive)
CPU_KEYWORDS = [
    "cpu",
    "processor",
    "cpu utilization",
    "cpu usage",
    "procesador",
]

# Palabras clave para detectar items de Memory / RAM (en minúsculas)
MEMORY_KEYWORDS = [
    "memory",
    "ram",
    "mem ",
    "memory utilization",
    "memory usage",
    "memoria",
    "virtual memory",
    "swap",
]
# ============================================================


# ------------------------------------------------------------------
# Función auxiliar: construir el endpoint JSON-RPC de Zabbix
# ------------------------------------------------------------------
API_ENDPOINT = f"{ZABBIX_URL.rstrip('/')}/api_jsonrpc.php"


def zabbix_request(method: str, params: dict) -> dict:
    """
    Realiza una llamada a la API de Zabbix usando JSON-RPC 2.0.

    Parámetros:
        method  - Método de la API (ej. 'hostgroup.get')
        params  - Diccionario con los parámetros del método

    Retorna:
        El valor del campo 'result' de la respuesta JSON.

    Lanza:
        SystemExit si ocurre un error HTTP o un error de la API.
    """
    headers = {
        "Content-Type": "application/json-rpc",
        # Autenticación con Bearer Token (Zabbix 5.4+ soporta este método)
        "Authorization": f"Bearer {API_TOKEN}",
    }

    payload = {
        "jsonrpc": "2.0",
        "method": method,
        "params": params,
        "id": 1,  # Identificador de la solicitud (puede ser cualquier número)
    }

    try:
        response = requests.post(
            API_ENDPOINT,
            headers=headers,
            data=json.dumps(payload),
            timeout=60,           # Tiempo máximo de espera en segundos
            verify=True,          # Verificar certificado SSL (cambia a False si usas cert. autofirmado)
        )
        response.raise_for_status()  # Lanza excepción si el código HTTP no es 2xx
    except requests.exceptions.ConnectionError:
        print(f"\n[ERROR] No se pudo conectar a: {API_ENDPOINT}")
        print("        Verifica que ZABBIX_URL sea correcto y el servidor esté accesible.")
        sys.exit(1)
    except requests.exceptions.Timeout:
        print(f"\n[ERROR] Tiempo de espera agotado al conectar con {API_ENDPOINT}")
        sys.exit(1)
    except requests.exceptions.HTTPError as e:
        print(f"\n[ERROR] HTTP {response.status_code}: {e}")
        sys.exit(1)

    data = response.json()

    # Verificar si la API retornó un error en el cuerpo JSON
    if "error" in data:
        err = data["error"]
        print(f"\n[ERROR API] Código {err.get('code')}: {err.get('message')} — {err.get('data')}")
        sys.exit(1)

    return data["result"]


# ------------------------------------------------------------------
# Función: clasificar un item como CPU, Memory o Ninguno
# ------------------------------------------------------------------
def classify_item(item_name: str) -> str | None:
    """
    Determina si un item corresponde a CPU o Memory basándose en su nombre.

    Parámetros:
        item_name - Nombre del item en Zabbix

    Retorna:
        'CPU'    si el nombre contiene alguna palabra clave de CPU
        'MEMORY' si el nombre contiene alguna palabra clave de Memory/RAM
        None     si no corresponde a ninguna categoría
    """
    name_lower = item_name.lower()

    # Verificar palabras clave de CPU
    for keyword in CPU_KEYWORDS:
        if keyword in name_lower:
            return "CPU"

    # Verificar palabras clave de Memory/RAM
    for keyword in MEMORY_KEYWORDS:
        if keyword in name_lower:
            return "MEMORY"

    return None  # No corresponde a ninguna categoría


# ------------------------------------------------------------------
# PASO 1: Obtener el ID del grupo de hosts "BANCO ESTADO"
# ------------------------------------------------------------------
def get_host_group_id(group_name: str) -> str:
    """
    Busca un grupo de hosts por nombre y retorna su ID.
    Termina el script si el grupo no existe.
    """
    print(f"\n[1/4] Buscando el grupo de hosts: '{group_name}'...")

    result = zabbix_request("hostgroup.get", {
        "output": ["groupid", "name"],
        "filter": {"name": [group_name]},
    })

    if not result:
        print(f"[ERROR] No se encontró ningún grupo con el nombre '{group_name}'.")
        print("        Verifica que el nombre sea exacto (respeta mayúsculas/minúsculas).")
        sys.exit(1)

    group = result[0]
    print(f"       ✓ Grupo encontrado: '{group['name']}' (ID: {group['groupid']})")
    return group["groupid"]


# ------------------------------------------------------------------
# PASO 2: Obtener todos los hosts del grupo
# ------------------------------------------------------------------
def get_hosts_in_group(group_id: str) -> list[dict]:
    """
    Retorna la lista de hosts que pertenecen al grupo indicado.
    Cada elemento contiene: hostid, host (hostname técnico), name (nombre visible).
    """
    print(f"\n[2/4] Obteniendo hosts del grupo (ID: {group_id})...")

    result = zabbix_request("host.get", {
        "output": ["hostid", "host", "name"],
        "groupids": [group_id],
        "sortfield": "name",
    })

    print(f"       ✓ {len(result)} host(s) encontrado(s).")
    return result


# ------------------------------------------------------------------
# PASO 3: Obtener items de CPU y Memory para todos los hosts
# ------------------------------------------------------------------
def get_cpu_memory_items(host_ids: list[str]) -> list[dict]:
    """
    Obtiene TODOS los items de los hosts indicados y filtra los que
    correspondan a CPU o Memory según las palabras clave configuradas.

    Retorna una lista de diccionarios con:
        hostid, hostname, itemid, name, status, category (CPU/MEMORY)
    """
    print(f"\n[3/4] Revisando items de {len(host_ids)} host(s)...")

    # Se solicitan todos los items de los hosts en una sola llamada
    # para evitar múltiples requests (más eficiente con muchos hosts)
    all_items = zabbix_request("item.get", {
        "output": ["itemid", "name", "status", "hostid"],
        "hostids": host_ids,
        "sortfield": "name",
        # status: 0 = Habilitado, 1 = Deshabilitado
    })

    print(f"       Total de items obtenidos: {len(all_items)}")
    print("       Clasificando items de CPU y Memory...")

    # Construir mapa hostid -> hostname para mostrar en el listado
    return all_items


# ------------------------------------------------------------------
# PASO 4: Habilitar los items deshabilitados
# ------------------------------------------------------------------
def enable_item(item_id: str) -> bool:
    """
    Habilita un item específico usando item.update.
    status=0 significa 'Habilitado' en Zabbix.

    Retorna True si fue exitoso, False si ocurrió un error.
    """
    try:
        result = zabbix_request("item.update", {
            "itemid": item_id,
            "status": 0,  # 0 = Habilitado
        })
        return bool(result)
    except SystemExit:
        # Capturar el sys.exit() del manejo de errores para continuar
        return False


# ------------------------------------------------------------------
# FUNCIÓN PRINCIPAL
# ------------------------------------------------------------------
def main():
    # Encabezado del script
    print("=" * 65)
    print("  ZABBIX - Habilitar Items CPU y Memory")
    print(f"  Servidor : {ZABBIX_URL}")
    print(f"  Grupo    : {GROUP_NAME}")
    print(f"  Fecha    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 65)

    # ---------- PASO 1: Obtener ID del grupo ----------
    group_id = get_host_group_id(GROUP_NAME)

    # ---------- PASO 2: Obtener hosts del grupo ----------
    hosts = get_hosts_in_group(group_id)

    if not hosts:
        print("\n[AVISO] El grupo existe pero no tiene hosts asociados. Fin del script.")
        sys.exit(0)

    # Construir mapa: hostid -> nombre del host (para mostrar en listado)
    host_map = {h["hostid"]: h["name"] or h["host"] for h in hosts}
    host_ids = list(host_map.keys())

    # ---------- PASO 3: Obtener y clasificar items ----------
    all_items = get_cpu_memory_items(host_ids)

    # Filtrar solo items de CPU y Memory
    relevant_items = []
    for item in all_items:
        category = classify_item(item["name"])
        if category:
            relevant_items.append({
                "hostid"  : item["hostid"],
                "hostname": host_map.get(item["hostid"], f"(Host {item['hostid']})"),
                "itemid"  : item["itemid"],
                "name"    : item["name"],
                "status"  : int(item["status"]),   # 0 = Habilitado, 1 = Deshabilitado
                "category": category,
            })

    if not relevant_items:
        print("\n[AVISO] No se encontraron items de CPU o Memory en los hosts del grupo.")
        sys.exit(0)

    # ---------- LISTADO PREVIO DE ITEMS ENCONTRADOS ----------
    print(f"\n{'=' * 65}")
    print(f"  LISTADO DE ITEMS CPU y MEMORY ENCONTRADOS ({len(relevant_items)} items)")
    print(f"{'=' * 65}")
    print(f"  {'HOST':<30} {'ITEM ID':<12} {'TIPO':<8} {'ESTADO':<14} NOMBRE")
    print(f"  {'-' * 30} {'-' * 12} {'-' * 8} {'-' * 14} {'-' * 20}")

    for item in relevant_items:
        estado = "HABILITADO" if item["status"] == 0 else "DESHABILITADO"
        # Truncar nombre del host y del item si son demasiado largos
        hostname_short = item["hostname"][:30]
        nombre_short   = item["name"][:50]
        print(
            f"  {hostname_short:<30} {item['itemid']:<12} {item['category']:<8} "
            f"{estado:<14} {nombre_short}"
        )

    print(f"\n  Total: {len(relevant_items)} item(s) encontrado(s).")

    # RESUMEN PREVIO

    total_cpu = sum(1 for i in relevant_items if i["category"] == "CPU")
    total_memory = sum(1 for i in relevant_items if i["category"] == "MEMORY")

    pendientes = [i for i in relevant_items if i["status"] == 1]
    habilitados = [i for i in relevant_items if i["status"] == 0]

    print("\n" + "=" * 65)
    print("RESUMEN ACTUAL")
    print("=" * 65)
    print(f"Hosts procesados         : {len(hosts)}")
    print(f"Items CPU encontrados    : {total_cpu}")
    print(f"Items Memory encontrados : {total_memory}")
    print(f"Items ya habilitados     : {len(habilitados)}")
    print(f"Items pendientes         : {len(pendientes)}")
    print("=" * 65)

    # ---------- CONFIRMACIÓN ANTES DE PROCEDER ----------
    print("\n" + "=" * 65)
    respuesta = input(
        "  ¿Deseas habilitar todos los items DESHABILITADOS? (s/n): "
    ).strip().lower()

    if respuesta not in ("s", "si", "sí", "yes", "y"):
        print("\n  Operación cancelada por el usuario. No se realizaron cambios.")
        sys.exit(0)

    # ---------- PASO 4: Habilitar items deshabilitados ----------
    print(f"\n[4/4] Habilitando items deshabilitados...")

    # Contadores para el resumen final
    total_cpu          = sum(1 for i in relevant_items if i["category"] == "CPU")
    total_memory       = sum(1 for i in relevant_items if i["category"] == "MEMORY")
    ya_habilitados     = 0
    recien_habilitados = 0
    errores            = 0
    errores_detalle    = []

    for item in relevant_items:
        if item["status"] == 0:
            # El item ya está habilitado — no hacer nada
            ya_habilitados += 1
        else:
            # El item está deshabilitado — intentar habilitarlo
            print(f"   Habilitando: [{item['category']}] {item['hostname']} → {item['name'][:55]}...")

            # Llamar a item.update directamente (sin capturar sys.exit aquí)
            try:
                result = zabbix_request("item.update", {
                    "itemid": item["itemid"],
                    "status": 0,
                })
                if result:
                    recien_habilitados += 1
                    print(f"              ✓ OK")
                else:
                    errores += 1
                    msg = f"item.update no retornó confirmación para itemid {item['itemid']}"
                    errores_detalle.append(msg)
                    print(f"              ✗ Sin confirmación de la API")
            except Exception as e:
                errores += 1
                msg = f"itemid {item['itemid']} ({item['name'][:40]}): {e}"
                errores_detalle.append(msg)
                print(f"              ✗ Error: {e}")

    # ---------- RESUMEN FINAL ----------
    print(f"\n{'=' * 65}")
    print("  RESUMEN FINAL")
    print(f"{'=' * 65}")
    print(f"  Hosts procesados          : {len(hosts)}")
    print(f"  Items CPU encontrados     : {total_cpu}")
    print(f"  Items Memory encontrados  : {total_memory}")
    print(f"  Items recién habilitados  : {recien_habilitados}")
    print(f"  Items ya habilitados      : {ya_habilitados}")
    print(f"  Errores encontrados       : {errores}")

    if errores_detalle:
        print(f"\n  Detalle de errores:")
        for err in errores_detalle:
            print(f"    - {err}")

    print("=" * 65)
    print(f"  Script finalizado: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 65)


# ------------------------------------------------------------------
# Punto de entrada del script
# ------------------------------------------------------------------
if __name__ == "__main__":
    main()

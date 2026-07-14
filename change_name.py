#!/usr/bin/env python3
"""
Script: zabbix_update_visible_names.py (Con Modo Prueba + Tags)
Descripción: Actualiza el 'Nombre Visible' y agrega/actualiza el tag 'SUCURSAL'
             en los hosts del grupo 'COOPEUCH', preservando todos los tags existentes.
"""

import requests
import json
import sys
import re
from datetime import datetime

# ============================================================
# CONFIGURACIÓN
# ============================================================
ZABBIX_URL    = "https://sim.itqlatam.com/"
API_TOKEN     = "a0f5ff2dc4daccaeed3a866c66e495c9"
GROUP_NAME    = "COOPEUCH"
TAG_NOMBRE    = "SUCURSAL"

# PARA PROBAR: Pon el Nombre Técnico del host que quieres testear (ej: "FS02-VA-SANP")
# PARA PRODUCCIÓN: Déjalo vacío "" para aplicar el cambio a TODO el grupo.
HOST_A_PROBAR = ""
# ============================================================

API_ENDPOINT = f"{ZABBIX_URL.rstrip('/')}/api_jsonrpc.php"


# ============================================================
# CAPA DE COMUNICACIÓN
# ============================================================

def zabbix_request(method: str, params: dict):
    headers = {
        "Content-Type": "application/json-rpc",
        "Authorization": f"Bearer {API_TOKEN}"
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
            print(f"[ERROR API] {data['error'].get('message')} - {data['error'].get('data')}")
            sys.exit(1)
        return data["result"]
    except Exception as err:
        print(f"[ERROR CONEXIÓN] {err}")
        sys.exit(1)


# ============================================================
# UTILIDADES DE PARSEO Y TAGS
# ============================================================

def clean_value(text: str) -> str:
    """Normaliza un valor: strip, colapsa espacios múltiples en uno, mayúsculas."""
    if not text:
        return ""
    return re.sub(r'\s+', ' ', text.strip()).upper()


def parse_description(description: str, host_technical: str) -> tuple:
    """Extrae sucursal, region y nombre desde la descripción del host."""
    region   = ""
    sucursal = ""

    region_match   = re.search(r'(?i)^region:\s*(.+)$',   description, re.MULTILINE)
    sucursal_match = re.search(r'(?i)^sucursal:\s*(.+)$', description, re.MULTILINE)

    if region_match:
        region = clean_value(region_match.group(1))
    if sucursal_match:
        sucursal = clean_value(sucursal_match.group(1))

    nombre = (host_technical.split('-')[0] or host_technical).upper()

    return sucursal, region, nombre


def get_tag_value(tags: list, tag_name: str) -> str:
    """Retorna el valor actual de un tag por nombre (insensible a mayúsculas), o '' si no existe."""
    tag_name_upper = tag_name.upper()
    for t in tags:
        if t.get("tag", "").upper() == tag_name_upper:
            return t.get("value", "")
    return ""


def merge_tags(existing_tags: list, tag_name: str, tag_value: str) -> list:
    """
    Retorna la lista de tags con tag_name seteado a tag_value.
    Elimina TODAS las variantes del tag (ej: 'sucursal', 'Sucursal', 'SUCURSAL')
    antes de agregar el nuevo en mayúsculas, evitando duplicados por diferencia de case.
    Preserva todos los demás tags existentes intactos.
    """
    tag_name_upper = tag_name.upper()
    filtered = [t for t in existing_tags if t.get("tag", "").upper() != tag_name_upper]
    filtered.append({"tag": tag_name, "value": tag_value})
    return filtered


# ============================================================
# LÓGICA PRINCIPAL
# ============================================================

def main():
    SEP = "=" * 130
    print(SEP)
    print("  ZABBIX — Actualización Masiva: Nombres Visibles + Tag SUCURSAL")
    print(f"  Grupo Objetivo : {GROUP_NAME}")
    print(f"  Fecha          : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(SEP)

    # 1. Obtener ID del Grupo
    group_data = zabbix_request("hostgroup.get", {
        "filter": {"name": [GROUP_NAME]},
        "output": ["groupid"]
    })
    if not group_data:
        print(f"[ERROR] No se encontró el grupo '{GROUP_NAME}'.")
        sys.exit(1)
    group_id = group_data[0]["groupid"]

    # 2. Obtener hosts del grupo (con tags actuales incluidos)
    hosts_data = zabbix_request("host.get", {
        "groupids":   [group_id],
        "output":     ["hostid", "host", "name", "description"],
        "selectTags": ["tag", "value"],
        "sortfield":  "name"
    })

    if not hosts_data:
        print(f"[AVISO] No se encontraron hosts en el grupo '{GROUP_NAME}'.")
        sys.exit(0)

    # 3. Aplicar filtro de prueba si está configurado
    if HOST_A_PROBAR.strip():
        target = HOST_A_PROBAR.strip().upper()
        hosts_data = [h for h in hosts_data if h["host"].upper() == target]
        if not hosts_data:
            print(f"[AVISO] Modo prueba activo, pero no se encontró '{target}' en el grupo '{GROUP_NAME}'.")
            sys.exit(1)
        print(f"[MODO PRUEBA] Procesando únicamente el host: {target}\n")
    else:
        print(f"[MODO MASIVO] Procesando los {len(hosts_data)} hosts del grupo.\n")

    # 4. Analizar cada host y construir la lista de cambios pendientes
    W_TECH = 22
    W_CURR = 28
    W_NEW  = 32
    W_TAG  = 22

    print(
        f"  {'NOMBRE TÉCNICO':<{W_TECH}} | "
        f"{'NOMBRE VISIBLE ACTUAL':<{W_CURR}} | "
        f"{'NUEVO NOMBRE PROPUESTO':<{W_NEW}} | "
        f"{'TAG SUCURSAL':<{W_TAG}} | "
        f"ESTADO"
    )
    print("  " + "-" * (W_TECH + W_CURR + W_NEW + W_TAG + 40))

    hosts_to_update = []

    for h in hosts_data:
        host_id       = h["hostid"]
        tech_name     = h["host"]
        current_name  = h["name"]
        description   = h.get("description", "")
        existing_tags = h.get("tags", [])

        sucursal, region, nombre = parse_description(description, tech_name)

        # Sin datos suficientes en la descripción → omitir
        if not sucursal or not region:
            print(
                f"  {tech_name:<{W_TECH}} | {current_name:<{W_CURR}} | "
                f"{'—':<{W_NEW}} | {'—':<{W_TAG}} | "
                f"[OMITIDO] Sin 'Region:' o 'Sucursal:' en descripción."
            )
            continue

        new_name    = f"{sucursal}-{region}-{nombre}"   # ← guiones entre bloques
        tag_value   = sucursal                           # espacios dentro del valor
        current_tag = get_tag_value(existing_tags, TAG_NOMBRE)

        name_ok = (current_name == new_name)
        tag_ok  = (current_tag  == tag_value)

        # Sin cambios → marcar como al día y continuar
        if name_ok and tag_ok:
            print(
                f"  {tech_name:<{W_TECH}} | {current_name:<{W_CURR}} | "
                f"{new_name:<{W_NEW}} | {tag_value:<{W_TAG}} | [AL DÍA]"
            )
            continue

        # Construir descripción del estado
        pending = []
        if not name_ok:
            pending.append("Nombre")
        if not tag_ok:
            pending.append("Tag nuevo" if not current_tag else "Tag actualizado")
        status = ", ".join(pending) + " — pendiente"

        hosts_to_update.append({
            "hostid":       host_id,
            "tech_name":    tech_name,
            "current_name": current_name,
            "new_name":     new_name,
            "tag_value":    tag_value,
            "merged_tags":  merge_tags(existing_tags, TAG_NOMBRE, tag_value),
            "need_name":    not name_ok,
            "need_tag":     not tag_ok,
        })

        print(
            f"  {tech_name:<{W_TECH}} | {current_name:<{W_CURR}} | "
            f"{new_name:<{W_NEW}} | {tag_value:<{W_TAG}} | {status}"
        )

    print(SEP)
    print(f"  Resumen: {len(hosts_to_update)} hosts requieren actualización.")
    print(SEP)

    if not hosts_to_update:
        print("\n[INFO] No hay cambios pendientes por aplicar.")
        sys.exit(0)

    # 5. Confirmación del usuario
    confirmacion = input("\n¿Deseas aplicar los cambios en Zabbix? (s/n): ").strip().lower()
    if confirmacion != 's':
        print("\nOperación cancelada por el usuario.")
        sys.exit(0)

    # 6. Aplicar cambios en la API
    print("\n--- APLICANDO CAMBIOS EN LA API ---")
    exitos  = 0
    errores = 0

    for h in hosts_to_update:
        res = zabbix_request("host.update", {
            "hostid": h["hostid"],
            "name":   h["new_name"],
            "tags":   h["merged_tags"],
        })

        if res and "hostids" in res:
            changes = []
            if h["need_name"]:
                changes.append(f"nombre → {h['new_name']}")
            if h["need_tag"]:
                changes.append(f"tag {TAG_NOMBRE}={h['tag_value']}")
            print(f"  [OK]    {h['tech_name']} — {' | '.join(changes)}")
            exitos += 1
        else:
            print(f"  [ERROR] No se pudo actualizar {h['tech_name']}")
            errores += 1

    print("\n" + SEP)
    print(f"  Fin de la ejecución. Éxitos: {exitos} | Errores: {errores}")
    print(SEP)


if __name__ == "__main__":
    main()
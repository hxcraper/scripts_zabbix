#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Deshabilita únicamente los ítems de interfaces cuyo nombre contenga "Virtual address"
para el host f5-NAV-kenos1.bancoestado.cl en el grupo BANCO ESTADO.
"""

import os
import sys
import requests
from typing import Dict, List, Tuple

# ==========================
# Configuración
# ==========================
ZABBIX_URL = os.getenv("ZABBIX_URL", "https://sim.itqlatam.com/api_jsonrpc.php")
API_TOKEN = os.getenv("ZABBIX_API_TOKEN", "a0f5ff2dc4daccaeed3a866c66e495c9")

TARGET_GROUP = "BANCO ESTADO"
TARGET_HOST = "f5-dmz-cqn1.bancoestado.cl"

# ⚠️ IMPORTANTE: Dejar en True primero para auditar. Cambiar a False para deshabilitar realmente.
DRY_RUN = False  

# Palabra clave que define si un ítem debe ser deshabilitado
TARGET_KEYWORD = "virtual address"

headers = {
    "Content-Type": "application/json-rpc",
    "Authorization": f"Bearer {API_TOKEN}",
}

def zabbix_api(method: str, params: dict):
    payload = {
        "jsonrpc": "2.0",
        "method": method,
        "params": params,
        "id": 1,
    }
    r = requests.post(ZABBIX_URL, json=payload, headers=headers, verify=True, timeout=60)
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise RuntimeError(f"Error Zabbix API ({method}): {data['error']}")
    return data["result"]

def find_group_and_host(target_group: str, target_host: str) -> Tuple[str, dict]:
    grupo = zabbix_api("hostgroup.get", {"filter": {"name": [target_group]}})
    if not grupo:
        raise SystemExit(f"Error: Grupo '{target_group}' no encontrado.")
    groupid = grupo[0]["groupid"]

    hosts = zabbix_api(
        "host.get",
        {
            "groupids": groupid,
            "output": ["hostid", "host"],
            "filter": {"host": [target_host]},
        },
    )
    if not hosts:
        raise SystemExit(f"No se encontró el host '{target_host}' en el grupo '{target_group}'.")

    return groupid, hosts[0]

def get_host_items(hostid: str) -> List[dict]:
    return zabbix_api(
        "item.get",
        {
            "hostids": hostid,
            "output": ["itemid", "name", "status", "key_", "state"],
            "sortfield": "name",
            "sortorder": "ASC",
        },
    )

def process_virtual_addresses(items: List[dict]) -> Tuple[List[dict], List[dict]]:
    """
    Filtra los ítems que corresponden a 'Interface' y contienen 'Virtual address'.
    Separa los que ya están deshabilitados de los que están habilitados (candidatos a cambio).
    """
    to_disable = []
    already_disabled = []

    for item in items:
        name = str(item.get("name", ""))
        name_cf = name.casefold()

        # Validamos que sea un ítem de interfaz y que contenga la palabra clave "virtual address"
        if ("interface" in name_cf or "common" in name_cf) and TARGET_KEYWORD in name_cf:
            if item.get("status") == "0":  # 0 = Habilitado en Zabbix
                to_disable.append(item)
            else:                          # 1 = Deshabilitado en Zabbix
                already_disabled.append(item)

    return to_disable, already_disabled

def disable_items(items_to_disable: List[dict], dry_run: bool) -> List[dict]:
    changed = []
    for item in items_to_disable:
        if dry_run:
            print(f"[DRY_RUN] Se deshabilitaría: {item['name']} (itemid={item['itemid']})")
            changed.append(item)
        else:
            # status: 1 significa DESHABILITAR en la API de Zabbix
            zabbix_api("item.update", {"itemid": item["itemid"], "status": 1})
            print(f"[OK] Deshabilitado: {item['name']} (itemid={item['itemid']})")
            changed.append(item)
    return changed

def print_report(items, to_disable, already_disabled, changed_items, dry_run):
    print("\n" + "=" * 78)
    print("RESUMEN DE OPERACIÓN (VIRTUAL ADDRESSES)")
    print("=" * 78)
    print(f"Modo: {'AUDITORÍA / DRY_RUN' if dry_run else 'EJECUCIÓN REAL'}")
    print(f"Host Destino                                : {TARGET_HOST}")
    print(f"Ítems totales del host                      : {len(items)}")
    print(f"Ítems 'Virtual address' detectados totales  : {len(to_disable) + len(already_disabled)}")
    print(f"Ítems 'Virtual address' ya deshabilitados   : {len(already_disabled)}")
    print(f"Ítems 'Virtual address' activos             : {len(to_disable)}")
    print(f"Ítems {'a deshabilitar' if dry_run else 'deshabilitados'}               : {len(changed_items)}")
    print("=" * 78)

def main():
    if API_TOKEN == "REEMPLAZAR_CON_TOKEN_O_EXPORTAR_ZABBIX_API_TOKEN":
        print("ERROR: Debes configurar el token de Zabbix.")
        sys.exit(1)

    print(f"Buscando 'Virtual address' en host '{TARGET_HOST}' del grupo '{TARGET_GROUP}'")
    print(f"Modo actual: {'AUDITORÍA (DRY_RUN)' if DRY_RUN else 'EJECUCIÓN REAL'}\n")

    _, host = find_group_and_host(TARGET_GROUP, TARGET_HOST)
    items = get_host_items(host["hostid"])

    to_disable, already_disabled = process_virtual_addresses(items)

    changed_items = disable_items(to_disable, DRY_RUN)

    print_report(items, to_disable, already_disabled, changed_items, DRY_RUN)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
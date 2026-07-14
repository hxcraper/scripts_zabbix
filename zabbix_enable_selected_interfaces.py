#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Habilita únicamente los ítems de interfaces cuyo nombre contenga alguno de los
identificadores de la lista INTERFACES para el host f5-NAV-kenos1.bancoestado.cl.
"""

import os
import re
import sys
import requests
from collections import defaultdict
from typing import Dict, List, Set, Tuple

# ==========================
# Configuración
# ==========================
ZABBIX_URL = os.getenv("ZABBIX_URL", "https://sim.itqlatam.com/api_jsonrpc.php")
# Asegúrate de que este token sea válido y tenga permisos de Escritura
API_TOKEN = os.getenv("ZABBIX_API_TOKEN", "a0f5ff2dc4daccaeed3a866c66e495c9")

TARGET_GROUP = "BANCO ESTADO"
TARGET_HOST = "f5-dmz-cqn1.bancoestado.cl"

# ⚠️ IMPORTANTE: Dejar en True primero para probar. Cambiar a False para aplicar los cambios reales.
DRY_RUN = False  

# ==========================
# Lista de interfaces a procesar automáticamente
# ==========================

INTERFACES = [
    "/Common/172.16.180.2",
    "/Common/172.16.180.36",
    "/Common/172.16.180.100",
    "/Common/172.16.180.101",
    "/Common/172.16.180.72",
    "/Common/172.16.180.38",
    "/Common/172.16.180.34",
    "/Common/170.233.153.190",
    "/Common/172.16.180.9",
    "/Common/172.16.180.39",
    "/Common/172.16.180.52",
    "/Common/172.16.180.70",
    "/Common/172.16.180.45",
    "/Common/172.16.180.44",
    "/Common/172.16.180.37",
    "/Common/172.16.180.13",
    "/Common/0.0.0.0",
    "/Common/172.16.180.4",
    "/Common/172.16.180.98",
    "/Common/172.16.180.67",
    "/Common/172.16.180.11",
    "/Common/172.16.180.99",
    "/Common/172.16.180.54",
    "/Common/172.16.180.75",
    "/Common/172.16.180.42",
    "/Common/172.16.180.78",
    "/Common/172.16.180.15",
    "/Common/172.16.180.50",
    "/Common/172.16.180.35",
    "/Common/172.16.180.68",
    "/Common/172.16.180.77",
    "/Common/172.16.180.69",
    "/Common/172.16.180.71",
    "/Common/172.16.180.102",
    "/Common/172.16.180.19",
    "/Common/172.16.180.103",
    "/Common/172.16.180.104",
    "/Common/172.16.180.105",
    "/Common/172.16.180.74",
    "/Common/1.2.4.5",
    "/Common/172.16.180.47",
    "/Common/172.16.180.46",
]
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

# --------------------------
# Normalización / limpieza ajustada para IPs y Paths de F5
# --------------------------
PAREN_RE = re.compile(r"\(([^()]*)\)")
PREFIX_RE = re.compile(r"^\s*interfaz\s+", re.IGNORECASE)
SPACES_RE = re.compile(r"\s+")

def clean_interface_name(name: str) -> str:
    if name is None:
        return ""
    value = str(name).strip()
    
    # Si viene con formato F5 /Common/IP, extraemos solo la IP o el identificador final
    if value.startswith("/Common/"):
        value = value.replace("/Common/", "")

    value = PREFIX_RE.sub("", value).strip()
    matches = PAREN_RE.findall(value)
    if matches:
        value = matches[-1].strip()

    return SPACES_RE.sub(" ", value).strip()

def unique_preserve_order(values: List[str]) -> List[str]:
    seen = set()
    result = []
    for v in values:
        key = v.casefold()
        if v and key not in seen:
            seen.add(key)
            result.append(v)
    return result

def build_identifiers(raw_interfaces: List[str]) -> List[str]:
    cleaned = [clean_interface_name(x) for x in raw_interfaces]
    return unique_preserve_order(cleaned)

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

def process_items(items: List[dict], identifiers: List[str]) -> Tuple[Dict[str, List[dict]], Set[str], List[dict], List[dict], List[dict]]:
    identifiers_sorted = sorted(identifiers, key=lambda x: len(x), reverse=True)
    matched_by_identifier: Dict[str, List[dict]] = defaultdict(list)
    matched_itemids: Set[str] = set()
    matched_items_map: Dict[str, dict] = {}
    disabled_matched_map: Dict[str, dict] = {}
    enabled_matched_map: Dict[str, dict] = {}

    for item in items:
        name = str(item.get("name", ""))
        name_cf = name.casefold()

        # Validamos tanto 'interface' como '/common/' por si los ítems de F5 están nombrados con el path
        if "interface" not in name_cf and "common" not in name_cf:
            continue

        this_item_matched = False
        for ident in identifiers_sorted:
            if ident.casefold() in name_cf:
                matched_by_identifier[ident].append(item)
                this_item_matched = True

        if this_item_matched:
            itemid = item["itemid"]
            matched_itemids.add(itemid)
            matched_items_map[itemid] = item
            if item.get("status") == "1":
                disabled_matched_map[itemid] = item
            else:
                enabled_matched_map[itemid] = item

    return (
        matched_by_identifier,
        matched_itemids,
        list(matched_items_map.values()),
        list(disabled_matched_map.values()),
        list(enabled_matched_map.values())
    )

def enable_items(disabled_items: List[dict], dry_run: bool) -> List[dict]:
    changed = []
    for item in disabled_items:
        if dry_run:
            print(f"[DRY_RUN] Se habilitaría: {item['name']} (itemid={item['itemid']})")
            changed.append(item)
        else:
            zabbix_api("item.update", {"itemid": item["itemid"], "status": 0})
            print(f"[OK] Habilitado: {item['name']} (itemid={item['itemid']})")
            changed.append(item)
    return changed

def print_report(raw_interfaces, identifiers, items, matched_by_identifier, matched_items_all, disabled_matched_items, already_enabled_matched_items, changed_items, dry_run):
    interface_items = [i for i in items if "interface" in str(i.get("name", "")).casefold() or "common" in str(i.get("name", "")).casefold()]
    found_identifiers = [ident for ident in identifiers if ident in matched_by_identifier]
    not_found_identifiers = [ident for ident in identifiers if ident not in matched_by_identifier]

    print("\n" + "=" * 78)
    print("RESUMEN FINAL")
    print("=" * 78)
    print(f"Modo: {'AUDITORÍA / DRY_RUN' if dry_run else 'EJECUCIÓN REAL'}")
    print(f"Host Destino                            : {TARGET_HOST}")
    print(f"Interfaces originales recibidas         : {len(raw_interfaces)}")
    print(f"Identificadores normalizados únicos     : {len(identifiers)}")
    print(f"Ítems totales del host                  : {len(items)}")
    print(f"Ítems tipo 'Interface' encontrados      : {len(interface_items)}")
    print(f"Identificadores con coincidencia        : {len(found_identifiers)}")
    print(f"Identificadores NO encontrados          : {len(not_found_identifiers)}")
    print(f"Ítems coincidentes ya habilitados       : {len(already_enabled_matched_items)}")
    print(f"Ítems coincidentes deshabilitados       : {len(disabled_matched_items)}")
    print(f"Ítems {'a habilitar' if dry_run else 'habilitados'}           : {len(changed_items)}")
    print("=" * 78)

    # Bloque nuevo para listar detalladamente las interfaces no encontradas
    if not_found_identifiers:
        print("\n[!] DETALLE DE INTERFACES NO ENCONTRADAS EN EL HOST:")
        # Buscamos en la lista original cuál corresponde al identificador que faltó
        for original in raw_interfaces:
            if clean_interface_name(original) in not_found_identifiers:
                print(f"  - {original}")
        print("=" * 78)

def main():
    if API_TOKEN == "REEMPLAZAR_CON_TOKEN_O_EXPORTAR_ZABBIX_API_TOKEN":
        print("ERROR: Debes configurar el token de Zabbix.")
        sys.exit(1)

    print(f"Procesando host '{TARGET_HOST}' del grupo '{TARGET_GROUP}'")
    print(f"Modo actual: {'AUDITORÍA (DRY_RUN)' if DRY_RUN else 'EJECUCIÓN REAL'}\n")

    identifiers = build_identifiers(INTERFACES)
    _, host = find_group_and_host(TARGET_GROUP, TARGET_HOST)
    items = get_host_items(host["hostid"])

    matched_by_identifier, _, matched_items_all, disabled_matched_items, already_enabled_matched_items = process_items(
        items, identifiers
    )

    changed_items = enable_items(disabled_matched_items, DRY_RUN)

    print_report(
        INTERFACES, identifiers, items, matched_by_identifier,
        matched_items_all, disabled_matched_items, already_enabled_matched_items,
        changed_items, DRY_RUN
    )

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
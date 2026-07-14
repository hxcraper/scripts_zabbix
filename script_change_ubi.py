#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import json
import unicodedata
import requests
from tabulate import tabulate

# ============================================================
# CONFIGURACIÓN
# ============================================================
ZABBIX_URL = "https://sim.itqlatam.com/api_jsonrpc.php"
GROUP_NAME = "COOPEUCH"
TOKEN = "a0f5ff2dc4daccaeed3a866c66e495c9"

# ============================================================
# DICCIONARIO DE COORDENADAS
# ============================================================
COORDS = {
    "ALTO HOSPICIO": (-20.2713, -70.1005),
    "NUEVA IQUIQUE": (-20.2186, -70.1514),
    "ANTOFAGASTA": (-23.6525, -70.3954),
    "CALAMA": (-22.4624, -68.9272),
    "COPIAPO": (-27.3664, -70.3323),
    "COQUIMBO": (-29.9547, -71.3381),
    "LA SERENA": (-29.9045, -71.2503),
    "VALPARAISO": (-33.0461, -71.6202),
    "VINA DEL MAR": (-33.0245, -71.5518),
    "RANCAGUA": (-34.1681, -70.7442),
    "TALCA": (-35.4264, -71.6554),
    "CONCEPCION": (-36.8272, -73.0503),
    "TEMUCO": (-38.7394, -72.5904),
    "VALDIVIA": (-39.8142, -73.2454),
    "MAIPU": (-33.5104, -70.7574),
    "PROVIDENCIA": (-33.4284, -70.6184),
    "PUENTE ALTO": (-33.6154, -70.5754),
    "SAN BERNARDO": (-33.5924, -70.7044),
    # ... (Asegúrate de tener todas tus claves aquí)
}

# ============================================================
# FUNCIONES AUXILIARES
# ============================================================
def zbx(method, params):
    payload = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    headers = {
        "Content-Type": "application/json-rpc",
        "Authorization": f"Bearer {TOKEN}"
    }
    r = requests.post(ZABBIX_URL, headers=headers, json=payload, timeout=60)
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise Exception(f"API Error: {json.dumps(data['error'], indent=2)}")
    return data.get("result")

def normalize(text):
    if not text: return ""
    text = unicodedata.normalize("NFD", text.upper())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = re.sub(r"\(.*?\)", " ", text)
    for p in ["GERENCIA", "SDWAN", "RM"]:
        text = re.sub(rf"\b{p}\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()

# ============================================================
# FLUJO PRINCIPAL
# ============================================================
def main():
    print(f"[*] Obteniendo hosts del grupo {GROUP_NAME}...")
    group = zbx("hostgroup.get", {"filter": {"name": [GROUP_NAME]}})
    if not group: raise SystemExit("No existe el grupo.")
    
    hosts = zbx("host.get", {
        "groupids": group[0]["groupid"],
        "output": ["hostid", "name"],
        "selectTags": "extend",
        "selectInventory": ["location_lat", "location_lon"]
    })

    audit, updates = [], []
    for host in hosts:
        sucursal = next((t["value"] for t in host.get("tags", []) if t["tag"].upper() == "SUCURSAL"), host["name"])
        norm = normalize(sucursal)
        
        if norm in COORDS:
            lat, lon = COORDS[norm]
            inv = host.get("inventory") or {}
            audit.append([host["name"], norm, f"{inv.get('location_lat', '')}, {inv.get('location_lon', '')}", f"{lat}, {lon}"])
            updates.append({"hostid": host["hostid"], "lat": str(lat), "lon": str(lon)})

    print(tabulate(audit, headers=["Host Zabbix", "Match", "Actuales", "Nuevas"], tablefmt="grid"))
    
    if input(f"\n¿Aplicar {len(updates)} cambios? (s/n): ").lower() == 's':
        for item in updates:
            zbx("host.update", {
                "hostid": item["hostid"],
                "inventory_mode": 1, 
                "inventory": {"location_lat": item["lat"], "location_lon": item["lon"]}
            })
        print("[+] Actualización exitosa.")

if __name__ == "__main__":
    main()
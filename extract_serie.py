import requests

# ==========================
# Configuración de Zabbix API
# ==========================

ZABBIX_URL = "https://sim.itqlatam.com/api_jsonrpc.php"
API_TOKEN = "a0f5ff2dc4daccaeed3a866c66e495c9"
TARGET_GROUP = "MINSAL"

headers = {
    "Content-Type": "application/json-rpc",
    "Authorization": f"Bearer {API_TOKEN}"
}


def zabbix_api(method, params):
    payload = {
        "jsonrpc": "2.0",
        "method": method,
        "params": params,
        "id": 1
    }

    r = requests.post(
        ZABBIX_URL,
        json=payload,
        headers=headers,
        verify=True
    )

    r.raise_for_status()

    data = r.json()

    if "error" in data:
        raise Exception(data["error"])

    return data["result"]


# ====================================
# Buscar el grupo
# ====================================

groups = zabbix_api("hostgroup.get", {
    "filter": {
        "name": [TARGET_GROUP]
    }
})

if not groups:
    raise Exception(f"No existe el grupo '{TARGET_GROUP}'")

group_id = groups[0]["groupid"]

print(f"Grupo encontrado: {TARGET_GROUP} ({group_id})")


# ====================================
# Obtener hosts + inventario
# ====================================

hosts = zabbix_api("host.get", {
    "groupids": group_id,
    "output": [
        "hostid",
        "host",
        "name"
    ],
    "selectInventory": [
        "serialno_a",
        "serialno_b"
    ]
})

print(f"\nHosts encontrados: {len(hosts)}")
print("-" * 80)

for host in hosts:

    inventory = host.get("inventory", {})

    if isinstance(inventory, dict):
        serie = (
            inventory.get("serialno_a", "") or
            inventory.get("serialno_b", "") or
            "Item de serial no encontrado"
        )
    else:
        serie = "Item de serial no encontrado"

    
    

    print(f"{host['name']:<40} {serie}")
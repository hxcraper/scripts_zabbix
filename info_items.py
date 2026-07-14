import csv
import logging
from pyzabbix import ZabbixAPI

# --- CONFIGURACIÓN ---
ZABBIX_URL = "https://sim.itqlatam.com/api_jsonrpc.php"
ZABBIX_USER = "enrique.burotto"
ZABBIX_PASS = "oOB95904"

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')

def get_zabbix_connection():
    # Inicializamos el objeto primero
    zapi = ZabbixAPI(ZABBIX_URL)
    # Iniciamos sesión por separado
    zapi.login(ZABBIX_USER, ZABBIX_PASS)
    return zapi

def descargar_inventario_por_grupo():
    try:
        zapi = get_zabbix_connection()
        
        # Ahora zapi debería ser un objeto válido
        grupos = zapi.hostgroup.get(output=['groupid', 'name'])
        
        print("\n--- Grupos disponibles en Zabbix ---")
        for g in grupos:
            print(f"[{g['groupid']}] {g['name']}")
        
        group_id = input("\nIngrese el ID del grupo que desea exportar: ")
        
        nombre_grupo = next((g['name'] for g in grupos if g['groupid'] == group_id), "Grupo_Desconocido")
        nombre_archivo = f"Inventario_{nombre_grupo.replace(' ', '_')}.csv"
        
        logging.info(f"Obteniendo items del grupo: {nombre_grupo}...")
        
        items = zapi.item.get(
            groupids=group_id, 
            output=['itemid', 'name', 'status'], 
            selectHosts=['name']
        )
        
        with open(nombre_archivo, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['INFORMACION_GRUPO', nombre_grupo])
            writer.writerow(['ItemID', 'Host', 'Item Name', 'Status (0=Activo, 1=Desactivo)'])
            
            for i in items:
                host_name = i['hosts'][0]['name'] if i['hosts'] else "N/A"
                writer.writerow([i['itemid'], host_name, i['name'], i['status']])
        
        logging.info(f"Éxito: Archivo '{nombre_archivo}' generado.")
        
    except Exception as e:
        logging.error(f"Error en la conexión o ejecución: {e}")

if __name__ == "__main__":
    descargar_inventario_por_grupo()
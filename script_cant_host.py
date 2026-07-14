import pandas as pd
import os

# Configuración de los nombres de tus archivos
archivo_hosts = "Auditoria_Zabbix_Host.xlsx"
archivo_grupos = "Auditoria_Zabbix_Grupo.xlsx"
archivo_salida = "Auditoria_Zabbix_Host_Final.xlsx"

def unificar_reportes():
    # Validar que los archivos existan en la ruta
    if not os.path.exists(archivo_hosts) or not os.path.exists(archivo_grupos):
        print("❌ Error: Asegúrate de que ambos archivos Excel estén en esta misma carpeta.")
        return

    print("📖 Leyendo archivos Excel...")
    
    # 1. Cargar la pestaña 'Detalle por Host' del archivo de Hosts
    df_hosts = pd.read_excel(archivo_hosts, sheet_name="Detalle por Host")
    
    # 2. Cargar la pestaña 'Hosts' del archivo de Grupos
    df_grupos = pd.read_excel(archivo_grupos, sheet_name="Hosts")
    
    print("🧠 Cruzando información mediante 'Host ID'...")
    
    # 3. Crear un diccionario de mapeo {Host ID: Grupo} para que la búsqueda sea ultra rápida
    mapeo_grupos = dict(zip(df_grupos["Host ID"], df_grupos["Grupo"]))
    
    # 4. Rellenar la columna 'Grupos pertenecientes' usando el mapeo. 
    # Si un ID no se encuentra, le asignará "Sin Grupo"
    df_hosts["Grupos pertenecientes"] = df_hosts["Host ID"].map(mapeo_grupos).fillna("Sin Grupo")
    
    print(f"💾 Guardando el resultado en {archivo_salida}...")
    
    # 5. Exportar el nuevo archivo Excel (sin el índice numérico de pandas)
    df_hosts.to_excel(archivo_salida, index=False, sheet_name="Detalle por Host")
    
    print("✅ ¡Proceso completado con éxito! Tu archivo profesional ya está listo.")

if __name__ == "__main__":
    unificar_reportes()
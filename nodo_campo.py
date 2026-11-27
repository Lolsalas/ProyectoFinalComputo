
import argparse
import os
import socket
import threading
import time
from collections import deque

from comun import cargar_config, nuevo_id, Conexion

parser = argparse.ArgumentParser()
parser.add_argument("--id", required=True, help="El ID de este nodo (ej. nodo_1)")
parser.add_argument("--config", default="config_nodo.json", help="Ruta al archivo JSON")
args = parser.parse_args()

config = cargar_config(args.config)
ID_NODO = args.id
IP_NODO = config["nodos"][ID_NODO]["ip"]
PUERTO_NODO = config["nodos"][ID_NODO]["puerto"]
INICIO = time.time()

conexiones_activas = []         
lock_conexiones = threading.Lock()

mensajes_procesados = set()
orden_mensajes = deque()
MAX_RECORDADOS = 100000
lock_mensajes = threading.Lock()


def ya_procesado(id_msg):
    with lock_mensajes:
        if id_msg in mensajes_procesados:
            return True
        mensajes_procesados.add(id_msg)
        orden_mensajes.append(id_msg)
        if len(orden_mensajes) > MAX_RECORDADOS:
            mensajes_procesados.discard(orden_mensajes.popleft())
        return False


def hacer_broadcast(mensaje, remitente=None):
    with lock_conexiones:
        destinos = [c for c in conexiones_activas if c is not remitente]
    for conn in destinos:
        try:
            conn.enviar(mensaje)
        except OSError:
            quitar_conexion(conn)


def quitar_conexion(conn):
    with lock_conexiones:
        if conn in conexiones_activas:
            conexiones_activas.remove(conn)
    conn.cerrar()


def manejar_conexion(conn, direccion):
    print(f"[{ID_NODO}] Nueva conexión: {direccion}")
    for mensaje in conn.mensajes():
        id_msg = mensaje.get("id_mensaje")
        if id_msg is None or ya_procesado(id_msg):
            continue 
        mensaje.setdefault("huella", []).append(ID_NODO)

        codigo = mensaje.get("codigo_contenido")
        if codigo not in ("HEARTBEAT", "NODO_HB"): 
            print(f"[{ID_NODO}] {codigo} | folio={mensaje.get('folio', '-')}")

        hacer_broadcast(mensaje, remitente=conn)


        if codigo == "NODO_CMD" and mensaje.get("destino") == ID_NODO:
            atender_orden(mensaje)

    print(f"[{ID_NODO}] Conexión cerrada: {direccion}")
    quitar_conexion(conn)


def emitir(mensaje):
    mensaje.setdefault("huella", [ID_NODO])
    ya_procesado(mensaje["id_mensaje"])
    hacer_broadcast(mensaje)


def atender_orden(msg):
    if msg.get("accion") == "apagar":
        print(f"[{ID_NODO}] Orden de apagado recibida (folio {msg.get('folio')})")
        emitir({"id_mensaje": nuevo_id(), "codigo_contenido": "NODO_RES", "folio": msg.get("folio"),
                "nodo": ID_NODO, "ok": True, "mensaje": f"{ID_NODO} se apaga"})
        threading.Timer(0.5, os._exit, args=(0,)).start()
    else:
        emitir({"id_mensaje": nuevo_id(), "codigo_contenido": "NODO_RES", "folio": msg.get("folio"),
                "nodo": ID_NODO, "ok": False, "mensaje": f"acción desconocida {msg.get('accion')}"})


def registrar(sock, direccion):
    conn = Conexion(sock)
    with lock_conexiones:
        conexiones_activas.append(conn)
    threading.Thread(target=manejar_conexion, args=(conn, direccion), daemon=True).start()


def conectar_con_vecino(id_vecino, ip, puerto):
    while True:
        try:
            sock = socket.create_connection((ip, puerto), timeout=2)
            sock.settimeout(None)
            print(f"[{ID_NODO}] Enlace de malla hacia {id_vecino} ({ip}:{puerto})")
            registrar(sock, (ip, puerto))
            return
        except OSError:
            time.sleep(2)


def latido_nodo():
    while True:
        with lock_conexiones:
            n = len(conexiones_activas)
        emitir({"id_mensaje": nuevo_id(), "codigo_contenido": "NODO_HB", "nodo": ID_NODO,
                "ip": IP_NODO, "puerto": PUERTO_NODO, "conexiones": n,
                "pid": os.getpid(), "inicio": INICIO})
        time.sleep(config.get("intervalo_latido", 2.0))


servidor = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
servidor.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
servidor.bind((IP_NODO, PUERTO_NODO))
servidor.listen()
print(f"[{ID_NODO}] Operando en {IP_NODO}:{PUERTO_NODO}")

for id_vecino, datos in config["nodos"].items():
    if id_vecino != ID_NODO:
        threading.Thread(target=conectar_con_vecino,
                         args=(id_vecino, datos["ip"], datos["puerto"]), daemon=True).start()

threading.Thread(target=latido_nodo, daemon=True).start()

try:
    while True:
        sock, direccion = servidor.accept()
        registrar(sock, direccion)
except KeyboardInterrupt:
    print(f"[{ID_NODO}] Apagando")

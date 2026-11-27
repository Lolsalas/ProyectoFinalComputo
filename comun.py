
import json
import os
import socket
import subprocess
import sys
import threading
import uuid

DIR_BASE = os.path.dirname(os.path.abspath(__file__))


def cargar_config(ruta="config_nodo.json"):
    with open(ruta, "r", encoding="utf-8") as f:
        return json.load(f)


def guardar_config(config, ruta="config_nodo.json"):
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4, ensure_ascii=False)


def lanzar_proceso(script, argumentos, nombre_log):

    comando = [sys.executable, os.path.join(DIR_BASE, script), *argumentos]
    if os.name == "nt":
        subprocess.Popen(comando, cwd=DIR_BASE, creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        os.makedirs(os.path.join(DIR_BASE, "logs"), exist_ok=True)
        salida = open(os.path.join(DIR_BASE, "logs", nombre_log + ".log"), "a")
        subprocess.Popen(comando, cwd=DIR_BASE, stdout=salida, stderr=subprocess.STDOUT,
                         start_new_session=True, env={**os.environ, "PYTHONUNBUFFERED": "1"})


def nuevo_id():
    return str(uuid.uuid4())


def conectar_a_campo(config, nodo_preferido=None):

    nodos = list(config["nodos"].keys())
    if nodo_preferido in nodos:
        nodos.remove(nodo_preferido)
        nodos.insert(0, nodo_preferido)

    for id_nodo in nodos:
        datos = config["nodos"][id_nodo]
        try:
            s = socket.create_connection((datos["ip"], datos["puerto"]), timeout=2)
            s.settimeout(None)
            return s, id_nodo
        except OSError:
            continue
    return None, None


class Conexion:


    def __init__(self, sock):
        self.sock = sock
        self.lock = threading.Lock()
        self.buffer = ""

    def enviar(self, mensaje: dict):
        datos = (json.dumps(mensaje) + "\n").encode("utf-8")
        with self.lock:
            self.sock.sendall(datos)

    def mensajes(self):
        while True:
            try:
                data = self.sock.recv(4096)
            except OSError:
                return
            if not data:
                return
            self.buffer += data.decode("utf-8", errors="ignore")
            while "\n" in self.buffer:
                linea, self.buffer = self.buffer.split("\n", 1)
                linea = linea.strip()
                if not linea:
                    continue
                try:
                    yield json.loads(linea)
                except json.JSONDecodeError:
                    pass  

    def cerrar(self):
        try:
            self.sock.close()
        except OSError:
            pass

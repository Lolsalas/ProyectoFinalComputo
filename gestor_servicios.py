"""
GESTOR DE SERVICIOS (herramienta de administración, consola)
-----------------------------------------------------------
Se conecta a cualquier nodo como una célula más. Escucha los latidos (HEARTBEAT y NODO_HB)
para armar la topología: nodos disponibles, células conectadas y genes activos de cada una.
Envía órdenes GESTOR_CMD (con folio) a una célula concreta para dar de alta, baja o
modificar un microservicio. El sistema NO depende de que el gestor esté encendido.
"""
import argparse
import os
import threading
import time

from comun import cargar_config, conectar_a_campo, nuevo_id, Conexion

DIR_MICRO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "microservicios")

parser = argparse.ArgumentParser()
parser.add_argument("--nodo_destino", default=None, help="Nodo preferido (ej. nodo_1)")
parser.add_argument("--config", default="config_nodo.json")
args = parser.parse_args()

config = cargar_config(args.config)
TIMEOUT = config.get("timeout_latido", 6.0)

sock, nodo_actual = conectar_a_campo(config, args.nodo_destino)
if sock is None:
    print("No hay nodos disponibles.")
    raise SystemExit
conexion = Conexion(sock)

nodos = {}        # id_nodo -> {"conexiones", "visto"}
celulas = {}      # id_celula -> datos del último latido + "visto"
respuestas = {}   # folio -> respuesta GESTOR_RES
contador = 0


def escuchar():
    for msg in conexion.mensajes():
        codigo = msg.get("codigo_contenido")
        if codigo == "NODO_HB":
            nodos[msg["nodo"]] = {"conexiones": msg.get("conexiones"), "visto": time.time()}
        elif codigo == "HEARTBEAT":
            msg["visto"] = time.time()
            celulas[msg["id_celula"]] = msg
        elif codigo == "CELULA_BAJA":
            celulas.pop(msg["id_celula"], None)
        elif codigo == "GESTOR_RES":
            respuestas[msg["folio"]] = msg
    print("\n!! Conexión con el nodo perdida")


def mostrar_topologia():
    ahora = time.time()
    print(f"\n=== TOPOLOGÍA (gestor conectado a {nodo_actual}) ===")
    vivos = sorted(n for n, d in nodos.items() if ahora - d["visto"] < TIMEOUT)
    print("Nodos disponibles:", ", ".join(vivos) or "(esperando latidos...)")
    for nodo in sorted(set(vivos) | {c.get("nodo") for c in celulas.values()}):
        print(f"\n  [{nodo}]")
        for id_c, c in sorted(celulas.items()):
            if c.get("nodo") != nodo or ahora - c["visto"] > TIMEOUT:
                continue
            if c.get("tipo") != "servidor":
                print(f"     {id_c:<26} {c.get('tipo', '?').upper()}")
            else:
                genes = ", ".join(f"{a} v{s['version']}" for a, s in c.get("servicios", {}).items()) or "(sin genes)"
                extra = "  [SILENCIADA]" if c.get("mudo") else ""
                print(f"     {id_c:<26} servidor | genes: {genes}{extra}")
    print()


def mostrar_microservicios():
    print("\nMicroservicios disponibles en disco:")
    for f in sorted(os.listdir(DIR_MICRO)):
        if f.endswith(".py"):
            print("  -", f[:-3])
    print()


def ordenar(id_celula, accion, servicio=None, nuevo=None):
    global contador
    contador += 1
    folio = f"gestor-{contador:04d}"
    conexion.enviar({"id_mensaje": nuevo_id(), "codigo_contenido": "GESTOR_CMD", "folio": folio,
                     "destino": id_celula, "accion": accion, "servicio": servicio, "nuevo": nuevo,
                     "huella": ["gestor"]})
    limite = time.time() + 3
    while time.time() < limite:
        if folio in respuestas:
            r = respuestas.pop(folio)
            print(f"  {id_celula}: {'OK' if r['ok'] else 'ERROR'} - {r['mensaje']}")
            return
        time.sleep(0.05)
    print(f"  {id_celula}: sin respuesta (¿existe la célula?)")


def destinos(lista):
    """'todas' se expande a todas las células servidor vivas."""
    if lista == ["todas"]:
        return sorted(c for c, d in celulas.items()
                      if d.get("tipo") == "servidor" and time.time() - d["visto"] < TIMEOUT)
    return lista


AYUDA = """
Comandos:
  topologia                                   ver nodos, células y genes activos
  microservicios                              ver genes disponibles en disco
  alta <servicio> <celula> [celula ...]       activar un microservicio
  baja <servicio> <celula> [celula ...]       desactivar un microservicio
  modificar <actual> <nuevo> <celula> [...]   sustituir un gen (ej. suma -> suma_v2)
      (en lugar de la lista de células puedes escribir:  todas)
  silenciar <celula> | activar <celula>       la célula deja / vuelve a responder (prueba de ACK)
  salir
"""

threading.Thread(target=escuchar, daemon=True).start()
print(AYUDA)
print("Recolectando topología...")
time.sleep(config.get("intervalo_latido", 2.0) + 0.5)

while True:
    try:
        partes = input("gestor> ").split()
    except (EOFError, KeyboardInterrupt):
        break
    if not partes:
        continue
    cmd = partes[0].lower()
    if cmd == "topologia":
        mostrar_topologia()
    elif cmd == "microservicios":
        mostrar_microservicios()
    elif cmd in ("alta", "baja") and len(partes) >= 3:
        for cel in destinos(partes[2:]):
            ordenar(cel, cmd, servicio=partes[1])
    elif cmd == "modificar" and len(partes) >= 4:
        for cel in destinos(partes[3:]):
            ordenar(cel, "modificar", servicio=partes[1], nuevo=partes[2])
    elif cmd in ("silenciar", "activar") and len(partes) == 2:
        ordenar(partes[1], cmd)
    elif cmd == "salir":
        break
    else:
        print(AYUDA)

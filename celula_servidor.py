
import argparse
import importlib.util
import os
import threading
import time
import uuid

from comun import cargar_config, conectar_a_campo, nuevo_id, Conexion, lanzar_proceso

DIR_BASE = os.path.dirname(os.path.abspath(__file__))
DIR_MICRO = os.path.join(DIR_BASE, "microservicios")

parser = argparse.ArgumentParser()
parser.add_argument("--id", default=None, help="ID de la célula (si no, se genera)")
parser.add_argument("--nodo", default=None, help="Nodo preferido (ej. nodo_1)")
parser.add_argument("--genes", nargs="*", default=[], help="Microservicios iniciales (opcional)")
parser.add_argument("--config", default="config_nodo.json")
args = parser.parse_args()

config = cargar_config(args.config)
ID_CELULA = args.id or f"cel_{uuid.uuid4().hex[:6]}"

INTERVALO_LATIDO = config.get("intervalo_latido", 2.0)
TIMEOUT_LATIDO = config.get("timeout_latido", 6.0)
DISPONIBILIDAD_MIN = config.get("disponibilidad_minima", {})
MAX_POR_SERVICIO = config.get("max_celulas_por_servicio", 6)
ESPERA_CLON = config.get("espera_clon", 10.0)


genes = {}           
mudo = False          
apagando = False      
conn = None
nodo_actual = None
lock = threading.RLock()

topologia = {}        
pendientes = {}       
bajas = {}            
perdidas = {}        


def log(texto):
    print(f"[{ID_CELULA}] {texto}", flush=True)


def enviar(mensaje):
    try:
        if conn:
            conn.enviar(mensaje)
    except OSError:
        pass



def cargar_gen(archivo):

    ruta = os.path.join(DIR_MICRO, archivo + ".py")
    if not os.path.isfile(ruta):                                   
        raise ValueError(f"no existe {ruta}")
    spec = importlib.util.spec_from_file_location(f"gen_{archivo}_{time.time_ns()}", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)                                
    for atributo in ("NOMBRE", "VERSION", "CODIGO_REQ", "CODIGO_RES"):  
        if not hasattr(modulo, atributo):
            raise ValueError(f"al microservicio le falta {atributo}")
    if not callable(getattr(modulo, "ejecutar", None)):
        raise ValueError("al microservicio le falta la función ejecutar(operandos)")
    return modulo


def alta(archivo, reemplaza=None):

    modulo = cargar_gen(archivo)
    with lock:
        for nombre, otro in genes.items():
            if nombre not in (archivo, reemplaza) and otro.CODIGO_REQ == modulo.CODIGO_REQ:
                raise ValueError(f"ya hay un gen activo para {modulo.CODIGO_REQ} ({nombre})")
        if reemplaza:
            genes.pop(reemplaza, None)                            
        genes[archivo] = modulo                                  
    log(f"GEN ACTIVADO: {archivo} v{modulo.VERSION} -> atiende {modulo.CODIGO_REQ}")


def baja(archivo):
    with lock:
        if archivo not in genes:
            raise ValueError(f"{archivo} no está activo")
        del genes[archivo]                                     
    log(f"GEN DESACTIVADO: {archivo}")


def servicios_activos():
    with lock:
        return {a: {"nombre": m.NOMBRE, "version": m.VERSION, "codigo": m.CODIGO_REQ}
                for a, m in genes.items()}



def atender_solicitud(msg, gen):
    huella = msg.get("huella", []) + [ID_CELULA]
    folio = msg.get("folio")
    enviar({"id_mensaje": nuevo_id(), "codigo_contenido": "ACK", "folio": folio,
            "codigo_original": msg["codigo_contenido"], "id_celula": ID_CELULA,
            "huella": huella})
    try:
        resultado = gen.ejecutar(msg["operandos"])
    except Exception as e:
        resultado = f"ERROR: {e}"
    enviar({"id_mensaje": nuevo_id(), "codigo_contenido": gen.CODIGO_RES, "folio": folio,
            "id_solicitud_original": msg.get("id_mensaje"), "resultado": resultado,
            "id_celula": ID_CELULA, "version": gen.VERSION, "huella": huella})
    log(f"Atendí folio {folio}: {msg['codigo_contenido']} {msg['operandos']} = {resultado}")


def atender_gestor(msg):
    global mudo
    accion, servicio = msg.get("accion"), msg.get("servicio")
    try:
        if accion == "alta":
            alta(servicio)
        elif accion == "baja":
            baja(servicio)
        elif accion == "modificar":
            alta(msg["nuevo"], reemplaza=servicio)
        elif accion == "silenciar":
            mudo = True
        elif accion == "activar":
            mudo = False
        elif accion == "apagar":
            pass 
        else:
            raise ValueError(f"acción desconocida {accion}")
        ok, texto = True, f"{accion} OK. Genes: {list(genes)}"
    except Exception as e:
        ok, texto = False, str(e)
    enviar({"id_mensaje": nuevo_id(), "codigo_contenido": "GESTOR_RES", "folio": msg.get("folio"),
            "id_celula": ID_CELULA, "ok": ok, "mensaje": texto})

    if accion == "apagar":
        apagar_ordenadamente()
    else:
        latido()  


def apagar_ordenadamente():

    global apagando
    apagando = True  
    enviar({"id_mensaje": nuevo_id(), "codigo_contenido": "CELULA_BAJA", "id_celula": ID_CELULA})
    log("Baja ordenada por el administrador. Apagando...")
    threading.Timer(0.5, os._exit, args=(0,)).start()


def procesar(msg):
    codigo = msg.get("codigo_contenido")
    ahora = time.time()

    if codigo == "HEARTBEAT" and msg.get("tipo") == "servidor":
        if ahora - bajas.get(msg["id_celula"], 0) < ESPERA_CLON:
            return 
        with lock:
            topologia[msg["id_celula"]] = {"nodo": msg.get("nodo"),
                                           "servicios": msg.get("servicios", {}),
                                           "visto": ahora}
            pendientes.pop(msg["id_celula"], None)
        return

    if codigo == "CELULA_BAJA":
        with lock:
            topologia.pop(msg["id_celula"], None)  
            bajas[msg["id_celula"]] = ahora
        log(f"{msg['id_celula']} fue dada de baja por el administrador")
        return

    if codigo == "CLON_ANUNCIO":
        with lock:
            pendientes[msg["id_clon"]] = {"servicios": msg["servicios"], "expira": ahora + ESPERA_CLON}
            if msg["reemplaza"] in perdidas:
                perdidas[msg["reemplaza"]]["clon"] = msg["id_clon"]
        log(f"{msg['id_celula']} está clonando {msg['id_clon']} para reemplazar a {msg['reemplaza']}")
        return

    if codigo == "GESTOR_CMD":
        if msg.get("destino") == ID_CELULA:
            atender_gestor(msg)
        return

    with lock:
        gen = next((g for g in genes.values() if g.CODIGO_REQ == codigo), None)
    if gen and not mudo:
        threading.Thread(target=atender_solicitud, args=(msg, gen), daemon=True).start()



def latido():
    if apagando:
        return
    enviar({"id_mensaje": nuevo_id(), "codigo_contenido": "HEARTBEAT", "tipo": "servidor",
            "id_celula": ID_CELULA, "nodo": nodo_actual, "servicios": servicios_activos(),
            "mudo": mudo, "pid": os.getpid()})


def hilo_latido():
    while True:
        latido()
        time.sleep(INTERVALO_LATIDO)



def contar_disponibles(nombre_servicio):
    with lock:
        vivos = sum(1 for c in topologia.values()
                    if any(s["nombre"] == nombre_servicio for s in c["servicios"].values()))
        en_camino = sum(1 for p in pendientes.values() if nombre_servicio in p["servicios"])
    return vivos, en_camino


def resumen_disponibilidad(nombres):
    partes = []
    for n in sorted(nombres):
        vivos, _ = contar_disponibles(n)
        partes.append(f"{n} {vivos}/{DISPONIBILIDAD_MIN.get(n, 0)}")
    return ", ".join(partes)


def soy_la_elegida():
    with lock:
        return min(topologia) == ID_CELULA


def clonar(id_perdida, perdida):
    id_clon = f"clon_{uuid.uuid4().hex[:6]}"
    archivos = list(perdida["genes"])            
    servicios = sorted(set(perdida["genes"].values()))
    with lock:
        pendientes[id_clon] = {"servicios": servicios, "expira": time.time() + ESPERA_CLON}
        perdida["clon"] = id_clon
    enviar({"id_mensaje": nuevo_id(), "codigo_contenido": "CLON_ANUNCIO", "id_celula": ID_CELULA,
            "id_clon": id_clon, "reemplaza": id_perdida, "servicios": servicios})
    argumentos = ["--id", id_clon, "--genes", *archivos, "--config", os.path.abspath(args.config)]
    if perdida["nodo"]:
        argumentos += ["--nodo", perdida["nodo"]]
    lanzar_proceso("celula_servidor.py", argumentos, id_clon)  
    log(f"CLONACIÓN: generé {id_clon} para reemplazar a {id_perdida} "
        f"(genes {archivos}, nodo {perdida['nodo']})")


def hace_falta_reemplazo(perdida):

    servicios = set(perdida["genes"].values())
    debajo = []
    for s in servicios:
        vivos, en_camino = contar_disponibles(s)
        if vivos + en_camino >= MAX_POR_SERVICIO:
            return False, f"'{s}' ya está en el tope ({MAX_POR_SERVICIO})"
        if vivos + en_camino < DISPONIBILIDAD_MIN.get(s, 0):
            debajo.append(s)
    if debajo:
        return True, f"debajo del mínimo: {debajo}"
    return False, "la disponibilidad ya es suficiente"


def hilo_vigilante():
    while True:
        time.sleep(1)
        ahora = time.time()
        with lock:
            topologia[ID_CELULA] = {"nodo": nodo_actual, "servicios": servicios_activos(), "visto": ahora}

            for id_c, datos in list(topologia.items()):
                if ahora - datos["visto"] > TIMEOUT_LATIDO:
                    del topologia[id_c]
                    genes_perdidos = {a: s["nombre"] for a, s in datos["servicios"].items()}
                    log(f"FALLA DETECTADA: {id_c} (sin latido). Genes perdidos: {list(genes_perdidos)}")
                    if genes_perdidos:  
                        perdidas[id_c] = {"genes": genes_perdidos, "nodo": datos["nodo"], "clon": None}

            for id_p, p in list(pendientes.items()):
                if ahora > p["expira"]:
                    del pendientes[id_p]


        for id_perdida, perdida in list(perdidas.items()):
            clon = perdida["clon"]
            if clon and clon in topologia:        
                log(f"{clon} reemplazó a {id_perdida}. Disponibilidad: "
                    f"{resumen_disponibilidad(perdida['genes'].values())}. Clonación detenida.")
                del perdidas[id_perdida]
                continue
            if clon and clon in pendientes:       
                continue
            if clon:                              
                log(f"{clon} no arrancó; se reintentará el reemplazo de {id_perdida}")
                perdida["clon"] = None

            falta, motivo = hace_falta_reemplazo(perdida)
            if not falta:                         
                log(f"No se clona a {id_perdida}: {motivo}")
                del perdidas[id_perdida]
            elif soy_la_elegida():
                clonar(id_perdida, perdida)



for archivo in args.genes:
    try:
        alta(archivo)
    except Exception as e:
        log(f"No se pudo cargar {archivo}: {e}")

threading.Thread(target=hilo_latido, daemon=True).start()
threading.Thread(target=hilo_vigilante, daemon=True).start()

try:
    while True:
        sock, nodo_actual = conectar_a_campo(config, args.nodo)
        if sock is None:
            log("Ningún nodo disponible, reintentando...")
            time.sleep(2)
            continue
        conn = Conexion(sock)
        log(f"Conectada a {nodo_actual}. Genes activos: {list(genes) or 'ninguno'}")
        latido()
        for mensaje in conn.mensajes():
            procesar(mensaje)
        log(f"Se perdió la conexión con {nodo_actual}; buscando otro nodo...")
        conn = None
        time.sleep(1)
except KeyboardInterrupt:
    log("Apagando")

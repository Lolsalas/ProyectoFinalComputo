
import argparse
import os
import queue
import threading
import time
import tkinter as tk
import uuid
from tkinter import ttk, messagebox

from comun import (cargar_config, guardar_config, conectar_a_campo, nuevo_id, Conexion,
                   lanzar_proceso, DIR_BASE)

DIR_MICRO = os.path.join(DIR_BASE, "microservicios")

parser = argparse.ArgumentParser()
parser.add_argument("--nodo_destino", default=None, help="Nodo preferido (ej. nodo_1)")
parser.add_argument("--config", default="config_nodo.json")
args = parser.parse_args()
RUTA_CONFIG = os.path.abspath(args.config)

config = cargar_config(RUTA_CONFIG)
TIMEOUT = config.get("timeout_latido", 6.0)
INTERVALO = config.get("intervalo_latido", 2.0)
ID_ADMIN = f"admin_{uuid.uuid4().hex[:3]}"

entrada = queue.Queue()  
nodos = {}              
celulas = {}            
ordenes = {}            
conexion = None
nodo_actual = None
contador = 0


def hilo_red():
    global conexion, nodo_actual
    while True:
        sock, nodo = conectar_a_campo(cargar_config(RUTA_CONFIG), args.nodo_destino)
        if sock is None:
            entrada.put({"codigo_contenido": "_LOG", "texto": "Sin nodos disponibles, reintentando..."})
            time.sleep(2)
            continue
        conexion, nodo_actual = Conexion(sock), nodo
        entrada.put({"codigo_contenido": "_LOG", "texto": f"Conectado a {nodo}"})
        for mensaje in conexion.mensajes():
            entrada.put(mensaje)
        conexion = None
        entrada.put({"codigo_contenido": "_LOG", "texto": f"Se perdió {nodo}; buscando otro nodo..."})
        time.sleep(1)


def hilo_latido():
    while True:
        enviar({"id_mensaje": nuevo_id(), "codigo_contenido": "HEARTBEAT", "tipo": "admin",
                "id_celula": ID_ADMIN, "nodo": nodo_actual}, silencioso=True)
        time.sleep(INTERVALO)


def enviar(mensaje, silencioso=False):
    try:
        if conexion is None:
            raise OSError("sin conexión")
        conexion.enviar(mensaje)
        return True
    except OSError as e:
        if not silencioso:
            entrada.put({"codigo_contenido": "_LOG", "texto": f"No se pudo enviar: {e}"})
        return False


def log(texto):
    bitacora.insert(tk.END, time.strftime("%H:%M:%S ") + texto + "\n")
    bitacora.see(tk.END)


def procesar_mensaje(m):
    codigo = m.get("codigo_contenido")
    if codigo == "NODO_HB":
        m["visto"] = time.time()
        nodos[m["nodo"]] = m
    elif codigo == "HEARTBEAT":
        m["visto"] = time.time()
        celulas[m["id_celula"]] = m
    elif codigo == "CELULA_BAJA":
        celulas.pop(m["id_celula"], None)
    elif codigo in ("GESTOR_RES", "NODO_RES") and m.get("folio") in ordenes:
        log(f"{ordenes.pop(m['folio'])} -> {'OK' if m.get('ok') else 'ERROR'}: {m.get('mensaje')}")
    elif codigo == "_LOG":
        log(m["texto"])


def vivo(registro):
    return time.time() - registro["visto"] < TIMEOUT


def ordenar(codigo, destino, descripcion, **campos):
    global contador
    contador += 1
    folio = f"{ID_ADMIN}-{contador:04d}"
    if enviar({"id_mensaje": nuevo_id(), "codigo_contenido": codigo, "folio": folio,
               "destino": destino, "huella": [ID_ADMIN], **campos}):
        ordenes[folio] = descripcion
        log(f"[{folio}] {descripcion}...")


def seleccion():
    sel = arbol.selection()
    if not sel:
        return None, None
    tipo, ident = sel[0].split(":", 1)
    return tipo, ident


def celula_servidor_seleccionada():
    tipo, ident = seleccion()
    if tipo != "cel" or celulas.get(ident, {}).get("tipo") != "servidor":
        messagebox.showwarning("Selecciona una célula", "Selecciona una CÉLULA SERVIDOR en el árbol.")
        return None
    return ident


def microservicios_en_disco():
    return sorted(f[:-3] for f in os.listdir(DIR_MICRO) if f.endswith(".py"))


def celulas_destino():
    if aplicar_todas.get():
        destino = sorted(c for c, d in celulas.items() if d.get("tipo") == "servidor" and vivo(d))
        if not destino:
            messagebox.showwarning("Sin células", "No hay células servidor activas.")
        return destino
    cel = celula_servidor_seleccionada()
    return [cel] if cel else []


def accion_servicio(accion):
    servicio = combo_servicio.get()
    nuevo = combo_nuevo.get()
    if accion in ("alta", "baja", "modificar") and not servicio:
        messagebox.showwarning("Falta el servicio", "Elige un microservicio.")
        return
    if accion == "modificar" and not nuevo:
        messagebox.showwarning("Falta el servicio nuevo", "Elige el microservicio que lo sustituye.")
        return
    for cel in celulas_destino():
        if accion == "modificar":
            ordenar("GESTOR_CMD", cel, f"modificar {servicio} -> {nuevo} en {cel}",
                    accion="modificar", servicio=servicio, nuevo=nuevo)
        elif accion in ("alta", "baja"):
            ordenar("GESTOR_CMD", cel, f"{accion} de {servicio} en {cel}", accion=accion, servicio=servicio)
        else: 
            ordenar("GESTOR_CMD", cel, f"{accion} {cel}", accion=accion)



def crear_celula():
    nodo = combo_nodo_celula.get()
    if not nodo:
        messagebox.showwarning("Falta el nodo", "Elige el nodo al que se conectará la célula.")
        return
    id_cel = entrada_id_celula.get().strip() or f"cel_{uuid.uuid4().hex[:4]}"
    if id_cel in celulas and vivo(celulas[id_cel]):
        messagebox.showerror("Id repetido", f"Ya existe una célula viva llamada {id_cel}.")
        return
    genes = entrada_genes.get().split()
    argumentos = ["--id", id_cel, "--nodo", nodo, "--config", RUTA_CONFIG]
    if genes:
        argumentos += ["--genes", *genes]
    lanzar_proceso("celula_servidor.py", argumentos, id_cel)
    log(f"Célula {id_cel} lanzada en {nodo} con genes: {genes or 'ninguno'}")
    entrada_id_celula.delete(0, tk.END)


def apagar_celula():
    cel = celula_servidor_seleccionada()
    if cel and messagebox.askyesno("Apagar célula",
                                   f"¿Dar de baja {cel}?\nEs una baja intencional: no se clonará."):
        ordenar("GESTOR_CMD", cel, f"apagar {cel}", accion="apagar")



def crear_nodo():
    id_nodo = entrada_id_nodo.get().strip()
    ip = entrada_ip.get().strip() or "127.0.0.1"
    try:
        puerto = int(entrada_puerto.get())
    except ValueError:
        messagebox.showerror("Puerto inválido", "El puerto debe ser un número.")
        return
    if not id_nodo:
        messagebox.showwarning("Falta el id", "Escribe el id del nodo (ej. nodo_5).")
        return
    if id_nodo in nodos and vivo(nodos[id_nodo]):
        messagebox.showerror("Nodo activo", f"{id_nodo} ya está funcionando.")
        return

    cfg = cargar_config(RUTA_CONFIG)
    ocupado = [n for n, d in cfg["nodos"].items()
               if n != id_nodo and d["ip"] == ip and d["puerto"] == puerto]
    if ocupado:
        messagebox.showerror("Puerto ocupado", f"{ip}:{puerto} ya es de {ocupado[0]}.")
        return
    if cfg["nodos"].get(id_nodo) != {"ip": ip, "puerto": puerto}:
        cfg["nodos"][id_nodo] = {"ip": ip, "puerto": puerto}
        guardar_config(cfg, RUTA_CONFIG)
        log(f"{id_nodo} agregado a config_nodo.json ({ip}:{puerto})")

    lanzar_proceso("nodo_campo.py", ["--id", id_nodo, "--config", RUTA_CONFIG], id_nodo)
    log(f"Nodo {id_nodo} lanzado")
    sugerir_nodo_nuevo()


def apagar_nodo():
    tipo, ident = seleccion()
    if tipo != "nodo":
        messagebox.showwarning("Selecciona un nodo", "Selecciona un NODO en el árbol.")
        return
    if not (ident in nodos and vivo(nodos[ident])):
        messagebox.showinfo("Nodo apagado", f"{ident} ya está apagado.")
        return
    if messagebox.askyesno("Apagar nodo", f"¿Dar de baja {ident}?\n"
                                          "Sus células se reconectarán solas a otro nodo."):
        ordenar("NODO_CMD", ident, f"apagar {ident}", accion="apagar")


def sugerir_nodo_nuevo():
    """Llena el formulario con el siguiente id y puerto libres."""
    cfg = cargar_config(RUTA_CONFIG)
    i = 1
    while f"nodo_{i}" in cfg["nodos"] and f"nodo_{i}" in nodos and vivo(nodos[f"nodo_{i}"]):
        i += 1
    id_sugerido = f"nodo_{i}"
    datos = cfg["nodos"].get(id_sugerido)
    puerto = datos["puerto"] if datos else max(d["puerto"] for d in cfg["nodos"].values()) + 1
    for campo, valor in ((entrada_id_nodo, id_sugerido), (entrada_ip, datos["ip"] if datos else "127.0.0.1"),
                         (entrada_puerto, str(puerto))):
        campo.delete(0, tk.END)
        campo.insert(0, valor)


def poner(iid, padre, texto, valores):
    """Inserta o actualiza una fila del árbol (sin reconstruirlo, para que no parpadee)."""
    if arbol.exists(iid):
        arbol.item(iid, text=texto, values=valores)
        if arbol.parent(iid) != padre:
            arbol.move(iid, padre, "end")
    else:
        arbol.insert(padre, "end", iid=iid, text=texto, values=valores, open=True)


def refrescar_arbol():
    try:
        cfg_nodos = cargar_config(RUTA_CONFIG)["nodos"]
    except (OSError, ValueError):
        cfg_nodos = {}
    vigentes = set()
    vivas = {c: d for c, d in celulas.items() if vivo(d)}
    ids_nodos = sorted(set(cfg_nodos) | set(nodos) | {d.get("nodo") for d in vivas.values() if d.get("nodo")})

    for n in ids_nodos:
        activo = n in nodos and vivo(nodos[n])
        n_cel = sum(1 for d in vivas.values() if d.get("nodo") == n)
        poner(f"nodo:{n}", "", n, ("Nodo", f"{n_cel} células conectadas" if activo else "",
                                   "ACTIVO" if activo else "apagado"))
        vigentes.add(f"nodo:{n}")
        for c, d in sorted(vivas.items()):
            if d.get("nodo") != n:
                continue
            tipo = d.get("tipo")
            if tipo == "servidor":
                genes = ", ".join(f"{a} v{s['version']}" for a, s in d.get("servicios", {}).items()) or "(sin genes)"
                estado = "silenciada" if d.get("mudo") else "activa"
                valores = ("Célula servidor", genes, estado)
            else:
                valores = ({"gui": "GUI calculadora", "admin": "Administrador"}.get(tipo, tipo), "", "activa")
            poner(f"cel:{c}", f"nodo:{n}", c, valores)
            vigentes.add(f"cel:{c}")

    for iid in [i for n in arbol.get_children("") for i in (n, *arbol.get_children(n))]:
        if iid not in vigentes and arbol.exists(iid):
            arbol.delete(iid)

    minimos = config.get("disponibilidad_minima", {})
    partes = []
    for servicio in sorted(minimos):
        n = sum(1 for d in vivas.values() if d.get("tipo") == "servidor"
                and any(s["nombre"] == servicio for s in d.get("servicios", {}).values()))
        partes.append(f"{servicio}: {n}/{minimos[servicio]}")
    etiqueta_resumen.config(text="Disponibilidad  ·  " + "   ".join(partes) +
                                 f"     |     conectado a {nodo_actual or '—'}")

    combo_nodo_celula["values"] = [n for n in ids_nodos if n in nodos and vivo(nodos[n])]


def mostrar_info():
    tipo, ident = seleccion()
    ahora = time.time()
    lineas = []
    if tipo == "nodo":
        cfg = cargar_config(RUTA_CONFIG)["nodos"].get(ident, {})
        d = nodos.get(ident)
        activo = d is not None and vivo(d)
        lineas += [f"NODO {ident}", "",
                   f"Estado:            {'ACTIVO' if activo else 'APAGADO'}",
                   f"Dirección:         {cfg.get('ip', d and d.get('ip'))}:{cfg.get('puerto', d and d.get('puerto'))}"]
        if activo:
            lineas += [f"PID:               {d.get('pid')}",
                       f"Tiempo activo:     {int(ahora - d.get('inicio', ahora))} s",
                       f"Conexiones TCP:    {d.get('conexiones')} (nodos + células)",
                       f"Último latido:     hace {ahora - d['visto']:.1f} s"]
        cels = [(c, x) for c, x in celulas.items() if x.get("nodo") == ident and vivo(x)]
        lineas += ["", f"Células conectadas ({len(cels)}):"]
        for c, x in sorted(cels):
            genes = ", ".join(x.get("servicios", {})) if x.get("tipo") == "servidor" else x.get("tipo")
            lineas.append(f"  - {c}: {genes or '(sin genes)'}")
    elif tipo == "cel":
        d = celulas.get(ident)
        if d:
            lineas += [f"CÉLULA {ident}", "",
                       f"Tipo:              {d.get('tipo')}",
                       f"Nodo:              {d.get('nodo')}",
                       f"PID:               {d.get('pid', '-')}",
                       f"Último latido:     hace {ahora - d['visto']:.1f} s"]
            if d.get("tipo") == "servidor":
                lineas.append(f"Estado:            {'SILENCIADA (no manda ACK)' if d.get('mudo') else 'activa'}")
                lineas += ["", "Genes activos:"]
                for archivo, s in d.get("servicios", {}).items():
                    lineas.append(f"  - {archivo}  v{s['version']}  atiende {s['codigo']}")
                if not d.get("servicios"):
                    lineas.append("  (ninguno)")
    else:
        lineas = ["Selecciona un nodo o una célula en el árbol para ver su información."]

    texto = "\n".join(str(l) for l in lineas)
    if info.get("1.0", tk.END).strip() != texto.strip(): 
        info.delete("1.0", tk.END)
        info.insert(tk.END, texto)


def ciclo():
    while not entrada.empty():
        procesar_mensaje(entrada.get())
    ventana.after(200, ciclo)


def ciclo_vista():
    refrescar_arbol()
    mostrar_info()
    ventana.after(1000, ciclo_vista)



ventana = tk.Tk()
ventana.title(f"Administrador ADS - {ID_ADMIN}")
ventana.geometry("1320x760")
ventana.columnconfigure(0, weight=3)
ventana.columnconfigure(1, weight=2)
ventana.rowconfigure(1, weight=1)

estilo_btn = {"bg": "#1e90ff", "fg": "white", "font": ("Arial", 10, "bold"), "bd": 0,
              "cursor": "hand2", "activebackground": "#70a1ff", "padx": 8, "pady": 4}
estilo_peligro = {**estilo_btn, "bg": "#ff4757", "activebackground": "#ff6b81"}
estilo_ok = {**estilo_btn, "bg": "#2ed573", "activebackground": "#7bed9f"}

etiqueta_resumen = tk.Label(ventana, text="Disponibilidad ...", font=("Arial", 11, "bold"),
                            bg="#2f3542", fg="#f1f2f6", anchor="w", padx=10, pady=6)
etiqueta_resumen.grid(row=0, column=0, columnspan=2, sticky="we")

marco_arbol = tk.LabelFrame(ventana, text="Topología en tiempo real", font=("Arial", 11, "bold"))
marco_arbol.grid(row=1, column=0, sticky="nsew", padx=8, pady=8)
arbol = ttk.Treeview(marco_arbol, columns=("tipo", "detalle", "estado"))
arbol.heading("#0", text="Id")
arbol.heading("tipo", text="Tipo")
arbol.heading("detalle", text="Genes / detalle")
arbol.heading("estado", text="Estado")
arbol.column("#0", width=200)
arbol.column("tipo", width=130)
arbol.column("detalle", width=260)
arbol.column("estado", width=90)
arbol.pack(fill="both", expand=True)
arbol.bind("<<TreeviewSelect>>", lambda e: mostrar_info())

marco_info = tk.LabelFrame(ventana, text="Información", font=("Arial", 11, "bold"))
marco_info.grid(row=1, column=1, sticky="nsew", padx=8, pady=8)
info = tk.Text(marco_info, font=("Consolas", 10), bg="#f1f2f6", width=50)
info.pack(fill="both", expand=True)

acciones = tk.Frame(ventana)
acciones.grid(row=2, column=0, columnspan=2, sticky="we", padx=8)

p_serv = tk.LabelFrame(acciones, text="Servicios de la célula seleccionada", font=("Arial", 10, "bold"))
p_serv.grid(row=0, column=0, sticky="nsew", padx=4)
tk.Label(p_serv, text="Microservicio:").grid(row=0, column=0, sticky="w")
combo_servicio = ttk.Combobox(p_serv, values=microservicios_en_disco(), width=16, state="readonly")
combo_servicio.grid(row=0, column=1, padx=4, pady=2)
tk.Label(p_serv, text="Sustituir por:").grid(row=1, column=0, sticky="w")
combo_nuevo = ttk.Combobox(p_serv, values=microservicios_en_disco(), width=16, state="readonly")
combo_nuevo.grid(row=1, column=1, padx=4, pady=2)
tk.Button(p_serv, text="Dar de alta", **estilo_ok, command=lambda: accion_servicio("alta")).grid(row=0, column=2, padx=2, pady=2, sticky="we")
tk.Button(p_serv, text="Dar de baja", **estilo_peligro, command=lambda: accion_servicio("baja")).grid(row=0, column=3, padx=2, pady=2, sticky="we")
tk.Button(p_serv, text="Modificar", **estilo_btn, command=lambda: accion_servicio("modificar")).grid(row=1, column=2, padx=2, pady=2, sticky="we")
tk.Button(p_serv, text="Silenciar", **estilo_btn, command=lambda: accion_servicio("silenciar")).grid(row=2, column=2, padx=2, pady=2, sticky="we")
tk.Button(p_serv, text="Activar", **estilo_btn, command=lambda: accion_servicio("activar")).grid(row=2, column=3, padx=2, pady=2, sticky="we")
aplicar_todas = tk.BooleanVar(value=False)
tk.Checkbutton(p_serv, text="Aplicar a TODAS las células servidor",
               variable=aplicar_todas).grid(row=2, column=0, columnspan=2, sticky="w")

p_cel = tk.LabelFrame(acciones, text="Células servidor", font=("Arial", 10, "bold"))
p_cel.grid(row=0, column=1, sticky="nsew", padx=4)
tk.Label(p_cel, text="Id (opcional):").grid(row=0, column=0, sticky="w")
entrada_id_celula = tk.Entry(p_cel, width=16)
entrada_id_celula.grid(row=0, column=1, padx=4, pady=2)
tk.Label(p_cel, text="Nodo:").grid(row=1, column=0, sticky="w")
combo_nodo_celula = ttk.Combobox(p_cel, width=14, state="readonly")
combo_nodo_celula.grid(row=1, column=1, padx=4, pady=2)
tk.Label(p_cel, text="Genes (ej. suma resta):").grid(row=2, column=0, sticky="w")
entrada_genes = tk.Entry(p_cel, width=16)
entrada_genes.grid(row=2, column=1, padx=4, pady=2)
entrada_genes.insert(0, "suma resta multiplicacion division") 
tk.Button(p_cel, text="Crear célula", **estilo_ok, command=crear_celula).grid(row=0, column=2, padx=2, pady=2, sticky="we")
tk.Button(p_cel, text="Apagar seleccionada", **estilo_peligro, command=apagar_celula).grid(row=1, column=2, padx=2, pady=2, sticky="we")

p_nodo = tk.LabelFrame(acciones, text="Nodos del Campo de Datos", font=("Arial", 10, "bold"))
p_nodo.grid(row=0, column=2, sticky="nsew", padx=4)
tk.Label(p_nodo, text="Id:").grid(row=0, column=0, sticky="w")
entrada_id_nodo = tk.Entry(p_nodo, width=12)
entrada_id_nodo.grid(row=0, column=1, padx=4, pady=2)
tk.Label(p_nodo, text="IP:").grid(row=1, column=0, sticky="w")
entrada_ip = tk.Entry(p_nodo, width=12)
entrada_ip.grid(row=1, column=1, padx=4, pady=2)
tk.Label(p_nodo, text="Puerto:").grid(row=2, column=0, sticky="w")
entrada_puerto = tk.Entry(p_nodo, width=12)
entrada_puerto.grid(row=2, column=1, padx=4, pady=2)
tk.Button(p_nodo, text="Crear nodo", **estilo_ok, command=crear_nodo).grid(row=0, column=2, padx=2, pady=2, sticky="we")
tk.Button(p_nodo, text="Apagar seleccionado", **estilo_peligro, command=apagar_nodo).grid(row=1, column=2, padx=2, pady=2, sticky="we")

bitacora = tk.Text(ventana, height=8, font=("Consolas", 10), bg="#2f3542", fg="#f1f2f6")
bitacora.grid(row=3, column=0, columnspan=2, sticky="we", padx=8, pady=8)

ventana.after(3000, sugerir_nodo_nuevo) 
threading.Thread(target=hilo_red, daemon=True).start()
threading.Thread(target=hilo_latido, daemon=True).start()
ventana.after(200, ciclo)
ventana.after(1000, ciclo_vista)
ventana.mainloop()

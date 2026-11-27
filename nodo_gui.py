
import argparse
import os
import queue
import sqlite3
import threading
import time
import tkinter as tk
import uuid

from comun import cargar_config, conectar_a_campo, nuevo_id, Conexion

DIR_BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_DB = os.path.join(DIR_BASE, "operaciones.db")

parser = argparse.ArgumentParser()
parser.add_argument("--nodo_destino", required=True, help="ID del nodo al que se conectará (ej. nodo_1)")
parser.add_argument("--config", default="config_nodo.json", help="Ruta al archivo JSON")
args = parser.parse_args()

config = cargar_config(args.config)
MIN_ACK = config.get("min_ack", 2)
TIMEOUT_EVENTO = config.get("timeout_evento", 2.0)
TIMEOUT_LATIDO = config.get("timeout_latido", 6.0)

sock, nodo_actual = conectar_a_campo(config, args.nodo_destino)
if sock is None:
    print("Error: no se pudo conectar a ningún nodo. Inicia primero los nodos.")
    raise SystemExit
conexion = Conexion(sock)
ID_GUI = f"gui_{nodo_actual}_{uuid.uuid4().hex[:3]}"
print(f"{ID_GUI} conectada a {nodo_actual}")

entrada = queue.Queue() 
eventos = {}             
servidores = {}          
contador_folio = 0
operacion = ""


db = sqlite3.connect(RUTA_DB)
db.execute("""CREATE TABLE IF NOT EXISTS operaciones (
    folio TEXT PRIMARY KEY, gui TEXT, codigo TEXT, operacion TEXT, resultado TEXT,
    estado TEXT, acks INTEGER, fecha TEXT)""")
db.commit()


def guardar_historial(folio, ev, estado):
    db.execute("INSERT OR REPLACE INTO operaciones VALUES (?,?,?,?,?,?,?,?)",
               (folio, ID_GUI, ev["codigo"], ev["texto"], str(ev["resultado"]), estado,
                len(ev["acks"]), time.strftime("%Y-%m-%d %H:%M:%S")))
    db.commit()



def escuchar_nodo():
    for mensaje in conexion.mensajes():
        entrada.put(mensaje)
    entrada.put({"codigo_contenido": "_DESCONECTADO"})


def latido():
    while True:
        try:
            conexion.enviar({"id_mensaje": nuevo_id(), "codigo_contenido": "HEARTBEAT",
                             "tipo": "gui", "id_celula": ID_GUI, "nodo": nodo_actual})
        except OSError:
            return
        time.sleep(config.get("intervalo_latido", 2.0))


def escribir_log(texto):
    bitacora.insert(tk.END, texto + "\n")
    bitacora.see(tk.END)


def celulas_esperadas(codigo):
    ahora = time.time()
    return {id_c for id_c, d in servidores.items()
            if ahora - d["visto"] < TIMEOUT_LATIDO
            and any(s["codigo"] == codigo for s in d["servicios"].values())}


def procesar_mensaje(msg):
    codigo = msg.get("codigo_contenido", "")

    if codigo == "HEARTBEAT" and msg.get("tipo") == "servidor":
        servidores[msg["id_celula"]] = {"servicios": msg.get("servicios", {}), "visto": time.time()}
        return
    if codigo == "CELULA_BAJA":
        servidores.pop(msg["id_celula"], None) 
        return
    if codigo == "_DESCONECTADO":
        escribir_log("!! Se perdió la conexión con el nodo")
        return

    folio = msg.get("folio")
    ev = eventos.get(folio)
    if ev is None:
        return 

    if codigo == "ACK":
        if not ev["acks"]:
            escribir_log("   huella: " + " → ".join(msg.get("huella", [])))
        ev["acks"].add(msg["id_celula"])
        escribir_log(f"   [ACK {len(ev['acks'])}] de {msg['id_celula']}")
    elif codigo == ev["codigo"].replace("_REQ", "_RES"):
        if ev["resultado"] is None:
            ev["resultado"] = msg.get("resultado")
            escribir_log(f"   [RESPUESTA] {ev['resultado']}  (de {msg['id_celula']}, gen v{msg.get('version')})")
    revisar_evento(folio)


def revisar_evento(folio, por_tiempo=False):
    ev = eventos[folio]
    n_ack = len(ev["acks"])
    completo = ev["resultado"] is not None and n_ack >= MIN_ACK and ev["acks"] >= ev["esperadas"]
    if not completo and not por_tiempo:
        return  

    faltan = ev["esperadas"] - ev["acks"]
    if ev["resultado"] is not None and n_ack >= MIN_ACK:
        estado = "ACEPTADO"
        box.delete("1.0", tk.END)
        box.insert(tk.END, str(ev["resultado"]))
        global operacion
        operacion = str(ev["resultado"])
    else:
        estado = "RECHAZADO"
    escribir_log(f"[FIN] {folio}: {estado} | ACK {n_ack} (mínimo {MIN_ACK})"
                 + (f" | sin respuesta de: {', '.join(sorted(faltan))}" if faltan else ""))
    if estado == "RECHAZADO":
        box.delete("1.0", tk.END)
        box.insert(tk.END, "Error: evento no válido")
        operacion = ""
    guardar_historial(folio, ev, estado)
    del eventos[folio]


def ciclo():
    while not entrada.empty():
        procesar_mensaje(entrada.get())
    ahora = time.time()
    for folio in [f for f, ev in eventos.items() if ahora - ev["inicio"] > TIMEOUT_EVENTO]:
        revisar_evento(folio, por_tiempo=True)
    ventana.after(100, ciclo)

def ejemplo(char):
    global operacion
    operacion = operacion + char
    box.insert(tk.END, char)


def delete():
    global operacion
    operacion = ''
    box.delete('1.0', tk.END)


def send():
    global operacion, contador_folio
    if not operacion:
        return


    codigos = {'+': 'SUM_REQ', '-': 'SUB_REQ', '*': 'MUL_REQ', '/': 'DIV_REQ'}
    pos = None
    for i in range(len(operacion) - 1, 0, -1):
        if operacion[i] in codigos and operacion[i - 1] not in codigos:
            pos = i
            break
    if pos is None:
        escribir_log("Operación incompleta")
        return
    operador = operacion[pos]
    try:
        operandos = [float(operacion[:pos]), float(operacion[pos + 1:])]
    except ValueError:
        escribir_log("Error al leer los números")
        return

    contador_folio += 1
    folio = f"{ID_GUI}-{contador_folio:04d}"
    codigo = codigos[operador]
    mensaje = {"id_mensaje": nuevo_id(), "codigo_contenido": codigo, "folio": folio,
               "operandos": operandos, "huella": [ID_GUI]}
    eventos[folio] = {"codigo": codigo, "texto": operacion, "inicio": time.time(), "acks": set(),
                      "resultado": None, "esperadas": celulas_esperadas(codigo)}
    escribir_log(f"[INICIO] folio {folio} | {codigo} {operandos} | "
                 f"células esperadas: {len(eventos[folio]['esperadas'])}")
    try:
        conexion.enviar(mensaje)
    except OSError as e:
        escribir_log(f"Error al enviar: {e}")


def ver_historial():
    filas = db.execute("SELECT fecha, folio, operacion, resultado, estado, acks FROM operaciones "
                       "WHERE gui=? ORDER BY fecha DESC LIMIT 30", (ID_GUI,)).fetchall()
    win = tk.Toplevel(ventana)
    win.title(f"Historial de {ID_GUI}")
    t = tk.Text(win, width=100, height=25, font=("Consolas", 11))
    t.pack(fill="both", expand=True)
    t.insert(tk.END, "fecha               | folio | operación | resultado | estado | ACK\n")
    for f in filas:
        t.insert(tk.END, " | ".join(str(x) for x in f) + "\n")



ventana = tk.Tk()
ventana.title(f'Mi calculadora ADS - {ID_GUI}')
ventana.geometry('1320x700')

estilo_texto = {"bg": "#f1f2f6", "fg": "#2f3542", "font": ("Arial", 22, "bold"), "bd": 0, "padx": 10, "pady": 10}
estilo_num = {"bg": "#57606f", "fg": "#ffffff", "font": ("Arial", 16, "bold"), "bd": 0, "cursor": "hand2", "activebackground": "#747d8c", "activeforeground": "white"}
estilo_op = {"bg": "#1e90ff", "fg": "#ffffff", "font": ("Arial", 16, "bold"), "bd": 0, "cursor": "hand2", "activebackground": "#70a1ff", "activeforeground": "white"}
estilo_ac = {"bg": "#ff4757", "fg": "#ffffff", "font": ("Arial", 14, "bold"), "bd": 0, "cursor": "hand2", "activebackground": "#ff6b81", "activeforeground": "white"}
estilo_hist = {"bg": "#ffa502", "fg": "#ffffff", "font": ("Arial", 14, "bold"), "bd": 0, "cursor": "hand2", "activebackground": "#ff7f50", "activeforeground": "white"}

box = tk.Text(ventana, height=2, width=22, **estilo_texto)
box.grid(row=0, column=0, columnspan=4, padx=10, pady=10, sticky='we')

bitacora = tk.Text(ventana, width=70, font=("Consolas", 10), bg="#2f3542", fg="#f1f2f6")
bitacora.grid(row=0, column=4, rowspan=6, padx=10, pady=10, sticky='nsew')
ventana.grid_columnconfigure(4, weight=1)

tk.Button(ventana, text='AC', height=2, **estilo_ac, command=delete).grid(row=1, column=0, padx=10, pady=10, sticky='we', columnspan=2)
tk.Button(ventana, text='HISTORIAL', height=2, **estilo_hist, command=ver_historial).grid(row=1, column=2, padx=10, pady=10, sticky='we', columnspan=2)

botones = [('7', 2, 0), ('8', 2, 1), ('9', 2, 2), ('4', 3, 0), ('5', 3, 1), ('6', 3, 2),
           ('1', 4, 0), ('2', 4, 1), ('3', 4, 2), ('0', 5, 0), ('.', 5, 1)]
for texto, fila, col in botones:
    tk.Button(ventana, text=texto, height=2, width=5, **estilo_num,
              command=lambda c=texto: ejemplo(c)).grid(row=fila, column=col, padx=10, pady=10, sticky='we')
for texto, fila in (('+', 2), ('-', 3), ('*', 4), ('/', 5)):
    tk.Button(ventana, text=texto, height=2, width=5, **estilo_op,
              command=lambda c=texto: ejemplo(c)).grid(row=fila, column=3, padx=10, pady=10, sticky='we')
tk.Button(ventana, text='=', height=2, width=5, **estilo_op, command=send).grid(row=5, column=2, padx=10, pady=10, sticky='we')

escribir_log(f"{ID_GUI} conectada a {nodo_actual} | MIN_ACK = {MIN_ACK}")

threading.Thread(target=escuchar_nodo, daemon=True).start()
threading.Thread(target=latido, daemon=True).start()
ventana.after(100, ciclo)
ventana.mainloop()

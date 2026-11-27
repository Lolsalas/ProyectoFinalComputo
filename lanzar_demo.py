
import argparse
import os
import time

from comun import cargar_config, lanzar_proceso, DIR_BASE

parser = argparse.ArgumentParser()
parser.add_argument("--nodos", type=int, default=4)
parser.add_argument("--vacias", action="store_true")
parser.add_argument("--sin_gui", action="store_true")
parser.add_argument("--admin", action="store_true")
parser.add_argument("--config", default="config_nodo.json")
args = parser.parse_args()

config = cargar_config(os.path.join(DIR_BASE, args.config))
ids_nodos = list(config["nodos"])[:args.nodos]
CFG = ["--config", args.config]


def lanzar(nombre, script, *argumentos):
    lanzar_proceso(script, [*argumentos, *CFG], nombre)
    print("Lanzado:", nombre)


for nodo in ids_nodos:
    lanzar(nodo, "nodo_campo.py", "--id", nodo)
time.sleep(2)


GENES = ["suma", "resta", "multiplicacion", "division"]

for i, nodo in enumerate(ids_nodos, start=1):
    for letra in "abcd":                 
        id_cel = f"cel_n{i}_{letra}"
        genes = [] if args.vacias else ["--genes", *GENES]
        lanzar(id_cel, "celula_servidor.py", "--id", id_cel, "--nodo", nodo, *genes)
    if not args.sin_gui:
        lanzar(f"gui_{nodo}", "nodo_gui.py", "--nodo_destino", nodo)

if args.admin:
    lanzar("admin", "nodo_admin.py")

print("\nListo. Administración:  python nodo_admin.py   (o en consola: python gestor_servicios.py)")

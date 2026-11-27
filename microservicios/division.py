
NOMBRE = "division"
VERSION = "1.0"
CODIGO_REQ = "DIV_REQ"
CODIGO_RES = "DIV_RES"


def ejecutar(operandos):
    if operandos[1] == 0:
        return "N/A (división entre cero)"
    return operandos[0] / operandos[1]

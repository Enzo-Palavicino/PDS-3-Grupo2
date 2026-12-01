"""Inicio por rol (E6-01): saluda, pregunta qué hay que hacer hoy, ofrece las acciones grandes del
rol y muestra la lista del día (app/nucleo/lista_del_dia.py)."""

from dataclasses import dataclass
from datetime import date, datetime

from fastapi import APIRouter, Request

from app.modelos import Profesional, Rol
from app.nucleo.extraccion import ZONA_HORARIA
from app.nucleo.lista_del_dia import TipoItem, lista_del_dia
from app.nucleo.tratamientos import hoy_en_chile
from app.web.autenticacion import SesionBD, UsuarioActual
from app.web.plantillas import pagina

router = APIRouter()


@dataclass(frozen=True)
class Accion:
    ruta: str
    texto: str
    detalle: str
    icono: str


_BUSCAR = Accion("/residentes", "Buscar niño o niña", "Ver su ficha y antecedentes", "users")

# Solo se ofrecen acciones cuya página ya existe: «Agendar hora» llega con E7-01 #58 e
# «Informes» con E8-01 #62.
ACCIONES = {
    Rol.ENCARGADA_SALUD: [
        _BUSCAR,
        Accion("/digitalizacion", "Digitalizar documentos", "Subir, revisar y guardar", "scan-text"),
    ],
    Rol.PROFESIONAL: [
        _BUSCAR,
        Accion("/residentes", "Registrar atención", "Elige a la niña o niño", "stethoscope"),
        Accion("/borradores", "Revisar y firmar", "Tus registros sin firmar", "file-text"),
    ],
    Rol.DIRECTORA: [
        Accion("/residentes", "Buscar niño o niña", "Ver sus datos", "users"),
        Accion("/profesionales", "Profesionales", "Cuentas y accesos", "stethoscope"),
    ],
}

TITULO_DE_LA_LISTA = {
    Rol.ENCARGADA_SALUD: ("Lo que debes resolver hoy", "En orden: primero lo atrasado."),
    Rol.PROFESIONAL: ("Tus pendientes", "Lo que escribiste y falta firmar."),
    Rol.DIRECTORA: ("Salidas de hoy", "Niño, hora, lugar y acompañante."),
}

# Ícono y tono de cada tipo de ítem. El tono nunca va solo: la frase dice qué es.
ICONOS = {
    TipoItem.HORA: ("calendar", "info"),
    TipoItem.PEDIR_HORA: ("calendar", "warning"),
    TipoItem.CONTROL_ATRASADO: ("triangle-alert", "danger"),
    TipoItem.TRATAMIENTO: ("pill", "success"),
    TipoItem.PAGINAS: ("scan-text", "warning"),
    TipoItem.SIN_FIRMAR: ("file-text", "info"),
    TipoItem.SALIDA: ("calendar", "info"),
}

_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]  # fmt: skip


def fecha_larga(dia: date) -> str:
    """«martes 1 de diciembre», sin depender del locale del servidor."""
    return f"{_DIAS[dia.weekday()]} {dia.day} de {_MESES[dia.month - 1]}"


def saludo(momento: datetime) -> str:
    hora = momento.astimezone(ZONA_HORARIA).hour
    if 5 <= hora < 12:
        return "Buenos días"
    if 12 <= hora < 20:
        return "Buenas tardes"
    return "Buenas noches"


@router.get("/inicio")
def inicio(request: Request, sesion: SesionBD, usuario: UsuarioActual):
    hoy = hoy_en_chile()
    items = lista_del_dia(sesion, usuario, hoy)
    nombre = None
    if usuario.profesional_id is not None:
        profesional = sesion.get(Profesional, usuario.profesional_id)
        nombre = profesional.nombre.split()[0] if profesional else None
    return pagina(
        request,
        "inicio.html",
        usuario=usuario,
        saludo=saludo(datetime.now(ZONA_HORARIA)) + (f", {nombre}" if nombre else ""),
        fecha=fecha_larga(hoy),
        acciones=ACCIONES[usuario.rol],
        titulo_lista=TITULO_DE_LA_LISTA[usuario.rol],
        de_hoy=[item for item in items if not item.proximo(hoy)],
        proximos=[item for item in items if item.proximo(hoy)],
        iconos=ICONOS,
    )

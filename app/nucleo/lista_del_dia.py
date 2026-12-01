"""Lista del día: lo que cada usuario tiene que resolver hoy (E7-02 #59, que muestra el Inicio de
E6-01 #52).

Nadie escribe tareas: cada ítem sale de algo registrado y desaparece cuando se resuelve. No hay
tabla de tareas; la lista se calcula al leer, como `estado_vigente` en los tratamientos.

Este módulo define el formato del ítem (`ItemDelDia`) y la función que arma la lista. Por ahora
calcula solo lo que existe antes de la migración 0005 (#43):

- registros sin firmar de la profesional (atenciones en borrador y borradores de la IA);
- páginas digitalizadas listas para revisar (encargada de salud).

E7-02 #59 agrega las horas agendadas, los controles por pedir o atrasados, los tratamientos que
terminan y las salidas de la directora, con el mismo formato: el Inicio no cambia.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, time
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modelos import (
    Atencion,
    BorradorAtencion,
    DocumentoHistorico,
    EstadoAtencion,
    EstadoBorrador,
    EstadoDocumento,
    Residente,
    Rol,
    UsuarioWeb,
)


class TipoItem(StrEnum):
    """De qué sale el ítem. Define su ícono y su color en el Inicio."""

    HORA = "hora"  # hora agendada (E7-01 #58)
    PEDIR_HORA = "pedir_hora"  # próximo control sin hora
    CONTROL_ATRASADO = "control_atrasado"
    TRATAMIENTO = "tratamiento"  # tratamiento que termina
    PAGINAS = "paginas"  # páginas digitalizadas por revisar
    SIN_FIRMAR = "sin_firmar"  # registros por revisar y firmar
    SALIDA = "salida"  # lo que ve la directora: niño, hora, lugar y acompañante


@dataclass(frozen=True)
class ItemDelDia:
    """Una fila de la lista del día.

    - `frase`: lo que hay que hacer, en palabras de la casa («Firmar la atención de Emilia»).
    - `enlace`: el origen del ítem («Ver de dónde viene»). Siempre una ruta interna.
    - `detalle`: segunda línea opcional (lugar, qué llevar, fecha límite).
    - `hora`: si el ítem es a una hora fija de hoy.
    - `cantidad`: si el ítem agrupa varias cosas («12 páginas»). Se muestra en lugar de la hora.
    - `fecha`: el día del ítem; si es posterior a hoy va en «Próximos días».
    - `atrasado`: va primero y se marca como atrasado.
    """

    tipo: TipoItem
    frase: str
    enlace: str
    detalle: str = ""
    hora: time | None = None
    cantidad: int | None = None
    fecha: date | None = None
    atrasado: bool = False

    def proximo(self, hoy: date) -> bool:
        return self.fecha is not None and self.fecha > hoy


def ordenar(items: list[ItemDelDia], hoy: date) -> list[ItemDelDia]:
    """Orden fijo de #59: primero lo atrasado, después lo de hoy con hora (por hora), luego lo de
    hoy sin hora y al final los próximos días (por fecha)."""

    def clave(item: ItemDelDia):
        if item.atrasado:
            grupo = 0
        elif item.proximo(hoy):
            grupo = 3
        elif item.hora is not None:
            grupo = 1
        else:
            grupo = 2
        return (grupo, item.fecha or hoy, item.hora or time.max)

    return sorted(items, key=clave)


def lista_del_dia(sesion: Session, usuario: UsuarioWeb, hoy: date) -> list[ItemDelDia]:
    """La lista del día de un usuario, ya filtrada por su rol y sus asignaciones, y ordenada."""
    items: list[ItemDelDia] = []
    if usuario.rol == Rol.PROFESIONAL:
        items += _sin_firmar(sesion, usuario)
    elif usuario.rol == Rol.ENCARGADA_SALUD:
        items += _paginas_por_revisar(sesion)
    # Directora: solo salidas de hoy, que llegan con la agenda (E7-01 #58 y E7-02 #59).
    return ordenar(items, hoy)


def _nombre(residente: Residente) -> str:
    return residente.apodo or residente.nombres.split()[0]


def _sin_firmar(sesion: Session, usuario: UsuarioWeb) -> list[ItemDelDia]:
    """Lo que la profesional escribió y todavía no firma. Cada una ve solo lo suyo."""
    items = [
        ItemDelDia(
            TipoItem.SIN_FIRMAR,
            f"Firmar la atención de {_nombre(residente)}",
            f"/atenciones/{atencion.id}/firmar",
            detalle=f"{residente.nombres} {residente.apellidos} · registrada en la web",
        )
        for atencion, residente in sesion.execute(
            select(Atencion, Residente)
            .join(Residente, Atencion.residente_id == Residente.id)
            .where(
                Atencion.estado == EstadoAtencion.BORRADOR,
                Atencion.profesional_id == usuario.profesional_id,
            )
            .order_by(Atencion.id)
        )
    ]
    mensajes = sesion.scalar(
        select(func.count())
        .select_from(BorradorAtencion)
        .where(
            BorradorAtencion.estado == EstadoBorrador.PENDIENTE,
            BorradorAtencion.profesional_id == usuario.profesional_id,
        )
    )
    if mensajes:
        items.append(
            ItemDelDia(
                TipoItem.SIN_FIRMAR,
                "1 mensaje por revisar y firmar"
                if mensajes == 1
                else f"{mensajes} mensajes por revisar y firmar",
                "/borradores",
                detalle="Enviados por WhatsApp o Telegram",
                cantidad=mensajes,
            )
        )
    return items


def _paginas_por_revisar(sesion: Session) -> list[ItemDelDia]:
    """Páginas digitalizadas que la IA ya leyó y esperan la revisión de la encargada, agrupadas
    por niño."""
    por_residente: dict[int, list[int]] = defaultdict(list)
    residentes: dict[int, Residente] = {}
    for documento, residente in sesion.execute(
        select(DocumentoHistorico, Residente)
        .join(Residente, DocumentoHistorico.residente_id == Residente.id)
        .where(DocumentoHistorico.estado == EstadoDocumento.POR_REVISAR)
        .order_by(DocumentoHistorico.id)
    ):
        por_residente[residente.id].append(documento.id)
        residentes[residente.id] = residente
    items = []
    for residente_id, documentos in por_residente.items():
        residente = residentes[residente_id]
        cantidad = len(documentos)
        items.append(
            ItemDelDia(
                TipoItem.PAGINAS,
                f"{'1 página' if cantidad == 1 else f'{cantidad} páginas'} de "
                f"{_nombre(residente)} {'lista' if cantidad == 1 else 'listas'} para revisar",
                # Con una sola, directo a revisarla; con varias, a sus documentos en la ficha.
                f"/digitalizacion/{documentos[0]}"
                if cantidad == 1
                else f"/residentes/{residente_id}#archivos",
                detalle=f"{residente.nombres} {residente.apellidos} · documentos antiguos",
                cantidad=cantidad,
            )
        )
    return items

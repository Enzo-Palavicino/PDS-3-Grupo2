"""Ingreso de documentos históricos (E4-02); procesamiento en digitalizacion.py (E4-03).

No hace commit ni llama a IA. Los documentos subidos son la cola durable del worker.
"""

from collections.abc import Iterator, Sequence
from datetime import date
from typing import BinaryIO
from uuid import uuid4

from sqlalchemy.orm import Session

from app.modelos import (
    DocumentoHistorico,
    EstadoDocumento,
    Residente,
    Rol,
    TipoActor,
    TipoAdjunto,
    UsuarioWeb,
)
from app.nucleo.adjuntos import (
    TAMANO_MAXIMO_BYTES,
    detectar_mime,
    guardar_adjunto,
)
from app.nucleo.auditoria import Accion, registrar_evento
from app.nucleo.pdf import paginas_del_pdf, validar_pdf

MAXIMO_PAGINAS = 60
MAXIMO_LOTE_BYTES = 45 * 1024 * 1024
ERROR_PAGINAS = "La carga supera las 60 páginas. Sube la carpeta en partes de hasta 60 páginas."
ERROR_TAMANO = "La carga supera los 45 MB. Sube menos archivos juntos o comprime el PDF."


def _paginas_de_la_carga(
    archivos: Sequence[tuple[str, BinaryIO]],
) -> Iterator[tuple[str, int, bytes]]:
    if not archivos:
        raise ValueError("Selecciona un PDF o las fotos de la carpeta.")
    if len(archivos) > MAXIMO_PAGINAS:
        raise ValueError(ERROR_PAGINAS)
    bytes_restantes, paginas_restantes = MAXIMO_LOTE_BYTES, MAXIMO_PAGINAS
    for nombre, archivo in archivos:
        if not paginas_restantes:
            raise ValueError(ERROR_PAGINAS)
        contenido = archivo.read(bytes_restantes + 1)
        bytes_restantes -= len(contenido)
        if bytes_restantes < 0:
            raise ValueError(ERROR_TAMANO)
        mime = detectar_mime(contenido, maximo_bytes=MAXIMO_LOTE_BYTES)
        paginas = paginas_del_pdf(contenido, paginas_restantes) if mime == "application/pdf" else (contenido,)
        for numero, pagina in enumerate(paginas, start=1):
            paginas_restantes -= 1
            yield nombre, numero, pagina


def subir_carpeta(
    sesion: Session, residente_id: int, archivos: Sequence[tuple[str, BinaryIO]], usuario: UsuarioWeb
) -> str:
    """Guarda la carga y su procedencia. El llamador confirma o revierte la carga completa."""
    lote_id = uuid4().hex
    for nombre, numero, pagina in _paginas_de_la_carga(archivos):
        subir_documento(
            sesion, residente_id, pagina, nombre, None, usuario,
            lote_id=lote_id, numero_pagina=numero,
        )
    return lote_id


def subir_documento(
    sesion: Session,
    residente_id: int,
    contenido: bytes,
    nombre: str,
    tipo_documento: str | None,
    usuario: UsuarioWeb,
    fecha_original: date | None = None,
    *,
    lote_id: str | None = None,
    numero_pagina: int | None = None,
) -> DocumentoHistorico:
    """Guarda adjunto + documento + auditoría en la transacción del llamador."""
    if not usuario.activo or usuario.rol != Rol.ENCARGADA_SALUD:
        raise PermissionError(
            "Solo la encargada de salud puede subir documentos históricos."
        )
    if sesion.get(Residente, residente_id) is None:
        raise ValueError("Residente no encontrado.")
    if tipo_documento is not None:
        tipo_documento = tipo_documento.strip()
        if not tipo_documento or len(tipo_documento) > 120:
            raise ValueError("Indica el tipo de documento (hasta 120 caracteres).")
    maximo_bytes = MAXIMO_LOTE_BYTES if lote_id else TAMANO_MAXIMO_BYTES
    mime = detectar_mime(contenido, maximo_bytes=maximo_bytes)
    if mime == "application/pdf" and lote_id is None:
        validar_pdf(contenido)
    adjunto = guardar_adjunto(
        sesion,
        residente_id,
        contenido,
        nombre,
        TipoAdjunto.DOCUMENTO_HISTORICO,
        usuario,
        fecha_emision=fecha_original,
        maximo_bytes=maximo_bytes,
    )
    documento = DocumentoHistorico(
        residente_id=residente_id,
        adjunto_id=adjunto.id,
        tipo_documento=tipo_documento,
        fecha_original=fecha_original,
        subido_por=usuario.id,
        estado=EstadoDocumento.SUBIDO,
        intentos=0,
        proximo_intento_en=None,
    )
    sesion.add(documento)
    sesion.flush()
    detalle = {"residente_id": residente_id, "adjunto_id": adjunto.id}
    if lote_id:
        # El nombre de origen permanece en el adjunto. La auditoría guarda solo ids y orden.
        detalle.update(lote_id=lote_id, numero_pagina=numero_pagina)
    registrar_evento(
        sesion,
        Accion.DOCUMENTO_SUBIDO,
        TipoActor.USUARIO,
        actor_id=usuario.id,
        entidad="documento_historico",
        entidad_id=documento.id,
        detalle=detalle,
    )
    return documento

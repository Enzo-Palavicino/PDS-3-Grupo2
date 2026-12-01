"""Ingreso y seguimiento de documentos históricos. E4-03 consume la cola en la base."""

import logging
from datetime import date
from math import ceil
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import String, and_, cast, select
from starlette.datastructures import FormData

from app.logs import trazas_habilitadas
from app.modelos import (
    Adjunto,
    DocumentoHistorico,
    EstadoDocumento,
    EventoAuditoria,
    Residente,
    Rol,
    TipoActor,
    UsuarioWeb,
)
from app.nucleo.adjuntos import ArchivoNoPermitido, leer_adjunto
from app.nucleo.atenciones import ErrorDeAtencion
from app.nucleo.auditoria import Accion, registrar_evento
from app.nucleo.digitalizacion import (
    ESTADOS_PENDIENTES,
    OTRO_RESIDENTE,
    posibles_duplicados,
)
from app.nucleo.documentos import subir_carpeta
from app.nucleo.extraccion import TipoPagina
from app.nucleo.pdf import imagen_del_pdf
from app.nucleo.revision_documentos import (
    DocumentoDuplicado,
    DocumentoNoRevisable,
    descartar_documento,
    verificar_documento,
)
from app.nucleo.tratamientos import hoy_en_chile
from app.web.autenticacion import SesionBD, exigir_rol, verificar_csrf
from app.web.formulario_documentos import campos_del_formulario, filas_de_edicion
from app.web.plantillas import pagina

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/digitalizacion")
EncargadaSalud = Annotated[UsuarioWeb, Depends(exigir_rol(Rol.ENCARGADA_SALUD))]
ESTADOS = {
    "subido": "En espera de lectura",
    "leido": "En espera de lectura",
    "por_revisar": "Lista para revisar",
    "incorporado": "Guardada en la ficha",
    "error": "No pudimos leerla",
    "descartado": "Descartado",
}
ESTADOS_REVISABLES = {EstadoDocumento.POR_REVISAR, EstadoDocumento.ERROR}
TIPOS_PAGINA = {
    TipoPagina.REGISTRO_ATENCION: "Registro de atención",
    TipoPagina.INDICACIONES_MEDICAS: "Indicaciones médicas",
    TipoPagina.RECETA: "Receta",
    TipoPagina.EXAMEN: "Examen",
    TipoPagina.INFORME: "Informe",
    TipoPagina.OTRO: "Otro",
}
SALIDAS_SUGERIDAS = {
    TipoPagina.REGISTRO_ATENCION: "atencion",
    TipoPagina.INDICACIONES_MEDICAS: "atencion",
    TipoPagina.RECETA: "documento",
    TipoPagina.EXAMEN: "documento",
    TipoPagina.INFORME: "documento",
}


def _residente(sesion, residente_id):
    residente = sesion.get(Residente, residente_id)
    if residente is None:
        raise HTTPException(404, "Residente no encontrado.")
    return residente


def _documentos(sesion, residente_id):
    # Solo metadatos: no se carga la imagen, el texto leído ni el resultado clínico.
    filas = sesion.execute(
        select(
            DocumentoHistorico.id,
            DocumentoHistorico.estado,
            Adjunto.nombre_archivo,
            EventoAuditoria.detalle,
        )
        .join(Adjunto, Adjunto.id == DocumentoHistorico.adjunto_id)
        .outerjoin(EventoAuditoria, and_(
            EventoAuditoria.entidad == "documento_historico",
            EventoAuditoria.entidad_id == cast(DocumentoHistorico.id, String),
            EventoAuditoria.accion == Accion.DOCUMENTO_SUBIDO,
        ))
        .where(DocumentoHistorico.residente_id == residente_id)
        .order_by(DocumentoHistorico.id)
    ).all()
    return [
        {
            "id": f.id,
            "nombre": f.nombre_archivo,
            "estado": ESTADOS.get(f.estado, "Pendiente"),
            "leyendo": f.estado in ESTADOS_PENDIENTES,
            "revisable": f.estado in ESTADOS_REVISABLES,
            "error": f.estado == EstadoDocumento.ERROR,
            "lote": (f.detalle or {}).get("lote_id") or f"doc-{f.id}",
            "numero_pagina": (f.detalle or {}).get("numero_pagina", 1),
        }
        for f in filas
    ]


def _url_carpeta(residente_id: int, lote: str | None = None) -> str:
    url = f"/digitalizacion?residente_id={residente_id}&revisar=1"
    return f"{url}&lote={lote}" if lote else url


def _seguimiento(sesion, residente_id, lote_id):
    lotes = {}
    for documento in _documentos(sesion, residente_id):
        lotes.setdefault(documento["lote"], []).append(documento)
    seleccionado = lote_id or next(
        (lote for lote, paginas in reversed(lotes.items()) if any(
            d["leyendo"] or d["revisable"] for d in paginas
        )),
        next(reversed(lotes), None),
    )
    if lote_id is not None and lote_id not in lotes:
        raise HTTPException(404, "No encontramos esa carga en esta carpeta.")
    documentos = lotes.get(seleccionado, [])
    leyendo = sum(d["leyendo"] for d in documentos)
    errores = sum(d["error"] for d in documentos)
    minutos = ceil(leyendo * 14 / 60)
    resumen = {
        "total": len(documentos),
        "listas": len(documentos) - leyendo - errores,
        "leyendo": leyendo,
        "errores": errores,
        "duracion": (
            "cerca de 1 minuto" if minutos == 1 else f"unos {minutos} minutos"
        ),
        "primera": next((d["id"] for d in documentos if d["revisable"]), None),
    }
    return documentos, resumen, seleccionado, [
        {"id": lote, "nombre": paginas[0]["nombre"], "total": len(paginas)}
        for lote, paginas in reversed(lotes.items())
    ]


def _pagina(
    request,
    sesion,
    usuario,
    residente_id=None,
    error=None,
    status_code=200,
    revisar=False,
    lote=None,
):
    residente = _residente(sesion, residente_id) if residente_id is not None else None
    # Vincula la confirmación del formulario al residente que se mostró en pantalla.
    if residente and not revisar:
        request.session["digitalizacion_residente"] = residente.id
    documentos, avance, lote, cargas = (
        _seguimiento(sesion, residente.id, lote) if residente else ([], {}, None, [])
    )
    respuesta = pagina(
        request,
        "digitalizacion.html",
        usuario=usuario,
        residentes=[] if residente else list(
            sesion.scalars(
                select(Residente).order_by(Residente.apellidos, Residente.nombres)
            )
        ),
        residente=residente,
        documentos=documentos,
        avance=avance,
        lote=lote,
        cargas=cargas,
        revisar=revisar,
        carpeta=_url_carpeta(residente_id) if residente else None,
        error=error,
        status_code=status_code,
        exito=request.session.pop("digitalizacion_aviso", None),
    )
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


@router.get("")
def listar(
    request: Request,
    sesion: SesionBD,
    usuario: EncargadaSalud,
    residente_id: int | None = None,
    revisar: bool = False,
    lote: str | None = None,
):
    return _pagina(request, sesion, usuario, residente_id, revisar=revisar, lote=lote)


@router.get("/estados")
def estados(
    sesion: SesionBD, usuario: EncargadaSalud, residente_id: int, lote: str | None = None,
):
    _residente(sesion, residente_id)
    documentos, avance, _, _ = _seguimiento(sesion, residente_id, lote)
    return JSONResponse(
        {"documentos": documentos, "avance": avance},
        headers={"Cache-Control": "no-store, private"},
    )


@router.post("", dependencies=[Depends(verificar_csrf)])
def subir(
    request: Request,
    sesion: SesionBD,
    usuario: EncargadaSalud,
    residente_id: Annotated[int, Form()],
    archivos: Annotated[list[UploadFile], File()],
    confirmar_identidad: Annotated[bool, Form()] = False,
):
    try:
        _residente(sesion, residente_id)
        if (
            not confirmar_identidad
            or request.session.get("digitalizacion_residente") != residente_id
        ):
            raise ValueError(
                "Elige al niño o niña y confirma que es su carpeta antes de subir los archivos."
            )
        lote = subir_carpeta(
            sesion, residente_id,
            [(archivo.filename or "documento", archivo.file) for archivo in archivos],
            usuario,
        )
        sesion.commit()  # el worker solo se avisa después de persistir todo el lote
    except (ValueError, ArchivoNoPermitido) as exc:
        sesion.rollback()
        return _pagina(
            request,
            sesion,
            usuario,
            residente_id,
            error=str(exc),
            status_code=400,
        )
    finally:
        for archivo in archivos:
            archivo.file.close()
    avisar_documentos_pendientes(request)
    return RedirectResponse(_url_carpeta(residente_id, lote), status_code=303)


def avisar_documentos_pendientes(request: Request) -> None:
    """E4-03 registra app.state.worker_documentos con despertar().

    Sin ese worker, la cola queda persistida en subido. No se llama al procesador
    pendiente ni se simula una transición. Un worker que consulta la base puede
    recoger la cola aunque esta notificación falle o el servidor se reinicie.
    """
    worker = getattr(request.app.state, "worker_documentos", None)
    if worker is not None:
        try:
            worker.despertar()
        except Exception as error:
            # La subida ya fue confirmada; no inducir una segunda carga por un aviso fallido.
            logger.warning(
                "No se pudo despertar el worker de documentos (%s)",
                type(error).__name__,
                exc_info=trazas_habilitadas(),
            )


def _documento(sesion: SesionBD, documento_id: int) -> DocumentoHistorico:
    documento = sesion.get(DocumentoHistorico, documento_id)
    if documento is None:
        raise HTTPException(404, "Documento histórico no encontrado.")
    return documento


def _fecha_del_campo(valor: str | None) -> date | None:
    try:
        return date.fromisoformat(valor) if valor else None
    except (TypeError, ValueError):
        return None


def _carga_de_la_pagina(documentos, documento):
    actual = next(d for d in documentos if d["id"] == documento.id)
    return actual, [d for d in documentos if d["lote"] == actual["lote"]]


def _continuar(sesion, documento, destino_anterior):
    documentos = _documentos(sesion, documento.residente_id)
    actual, carga = _carga_de_la_pagina(documentos, documento)
    posicion = carga.index(actual)
    otras_cargas = [d for d in documentos if d["lote"] != actual["lote"]]
    siguientes = carga[posicion + 1:] + carga[:posicion] + otras_cargas
    pagina_siguiente = next((d["id"] for d in siguientes if d["revisable"]), None)
    if pagina_siguiente is not None:
        return f"/digitalizacion/{pagina_siguiente}"
    if actual["lote"].startswith("doc-"):
        return destino_anterior
    return _url_carpeta(documento.residente_id, actual["lote"])


def _revision(
    request, sesion, usuario, documento, error=None, formulario: FormData | None = None,
    status_code=200, duplicados=None, salida_elegida=None,
):
    residente = _residente(sesion, documento.residente_id)
    actual, carga = _carga_de_la_pagina(_documentos(sesion, residente.id), documento)
    campos = documento.campos or {}
    fecha = _fecha_del_campo(
        formulario.get("fecha_atencion.valor") if formulario is not None
        else (campos.get("fecha_atencion") or {}).get("valor")
    )
    ambiguedades = documento.ambiguedades or []
    posible_otro_nino = any(
        dato.get("campo") == "residente" and dato.get("motivo") == OTRO_RESIDENTE
        for dato in ambiguedades
    )
    tipo = (documento.salida or {}).get("tipo_pagina")
    tipo = tipo if isinstance(tipo, str) else None
    fecha_por_confirmar = fecha is not None and (
        fecha > hoy_en_chile() or (
            residente.fecha_nacimiento is not None and fecha < residente.fecha_nacimiento
        )
    )
    nombre_origen = actual["nombre"]
    if nombre_origen.endswith(".pdf"):
        nombre_origen += f" · Página {actual['numero_pagina']} del PDF"
    respuesta = pagina(
        request, "documento_revisar.html", usuario=usuario, documento=documento,
        residente=residente,
        titulo_revision=f"Página {carga.index(actual) + 1} de {len(carga)}",
        nombre_origen=nombre_origen,
        volver_a_carpeta=_url_carpeta(residente.id, actual["lote"]),
        exito=request.session.pop("digitalizacion_aviso", None),
        adjunto=sesion.get(Adjunto, documento.adjunto_id),
        verificador=sesion.get(UsuarioWeb, documento.revisado_por) if documento.revisado_por else None,
        secciones=filas_de_edicion(campos, formulario),
        fecha_por_confirmar=fecha_por_confirmar,
        posible_otro_nino=posible_otro_nino,
        tipo_sugerido=TIPOS_PAGINA.get(tipo),
        salida_sugerida=SALIDAS_SUGERIDAS.get(tipo),
        salida_elegida=salida_elegida or SALIDAS_SUGERIDAS.get(tipo),
        duplicados=documento.posibles_duplicados if duplicados is None else duplicados,
        estado=ESTADOS.get(documento.estado, "Guardada"), error=error, valores=formulario or {},
        puede_editar=documento.estado == EstadoDocumento.POR_REVISAR,
        puede_descartar=documento.estado in (EstadoDocumento.POR_REVISAR, EstadoDocumento.ERROR),
        status_code=status_code,
    )
    respuesta.headers["Cache-Control"] = "no-store, private"
    return respuesta


@router.get("/{documento_id:int}")
def revisar(documento_id: int, request: Request, sesion: SesionBD, usuario: EncargadaSalud):
    documento = _documento(sesion, documento_id)
    duplicados = documento.posibles_duplicados
    if documento.estado == EstadoDocumento.POR_REVISAR:
        campos = documento.campos or {}
        fecha = (campos.get("fecha_atencion") or {}).get("valor")
        duplicados = posibles_duplicados(
            sesion, documento.residente_id, _fecha_del_campo(fecha),
            [d["valor"] for d in campos.get("diagnosticos", []) if d.get("valor")],
        )
    registrar_evento(
        sesion, Accion.DOCUMENTO_LEIDO, TipoActor.USUARIO, usuario.id,
        entidad="documento_historico", entidad_id=documento.id,
    )
    sesion.commit()
    return _revision(request, sesion, usuario, documento, duplicados=duplicados)


@router.get("/{documento_id:int}/original")
def original(documento_id: int, sesion: SesionBD, usuario: EncargadaSalud):
    documento = _documento(sesion, documento_id)
    try:
        adjunto = leer_adjunto(sesion, documento.adjunto_id, usuario)
        contenido, mime = adjunto.contenido, adjunto.mime
        if mime == "application/pdf":
            contenido, mime = imagen_del_pdf(contenido), "image/png"
        sesion.commit()
    except (ArchivoNoPermitido, ValueError) as error:
        sesion.rollback()
        raise HTTPException(400, str(error)) from error
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error
    return Response(contenido, media_type=mime, headers={
        "Content-Disposition": "inline",
        "Cache-Control": "no-store, private",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
    })


@router.post("/{documento_id:int}/incorporar", dependencies=[Depends(verificar_csrf)])
async def incorporar(
    documento_id: int, request: Request, sesion: SesionBD, usuario: EncargadaSalud
):
    documento = _documento(sesion, documento_id)
    formulario = await request.form()
    try:
        campos = campos_del_formulario(formulario, documento.campos or {})
        profesional = formulario.get("profesional_texto", "")
        if not isinstance(profesional, str):
            raise ErrorDeAtencion("El profesional debe indicarse como texto.")
        atencion = verificar_documento(
            sesion, documento.id, usuario, campos, profesional,
            formulario.get("verificado") == "true",
        )
        sesion.commit()
    except (ErrorDeAtencion, ValueError) as error:
        sesion.rollback()
        return _revision(
            request, sesion, usuario, documento, error=str(error), formulario=formulario,
            status_code=409 if isinstance(error, (DocumentoNoRevisable, DocumentoDuplicado)) else 400,
            duplicados=error.ids if isinstance(error, DocumentoDuplicado) else None,
            salida_elegida="atencion",
        )
    request.session["digitalizacion_aviso"] = "Listo, guardamos la página en la ficha."
    return RedirectResponse(
        _continuar(sesion, documento, f"/residentes/{atencion.residente_id}#atencion-{atencion.id}"),
        status_code=303,
    )


@router.post("/{documento_id:int}/descartar", dependencies=[Depends(verificar_csrf)])
def descartar(
    documento_id: int, request: Request, sesion: SesionBD, usuario: EncargadaSalud,
    motivo: Annotated[str, Form()] = "",
):
    documento = _documento(sesion, documento_id)
    try:
        descartar_documento(sesion, documento.id, usuario, motivo)
        sesion.commit()
    except ErrorDeAtencion as error:
        sesion.rollback()
        return _revision(
            request, sesion, usuario, documento, error=str(error),
            formulario=FormData({"motivo": motivo}),
            status_code=409 if isinstance(error, DocumentoNoRevisable) else 400,
            salida_elegida="descartar",
        )
    request.session["digitalizacion_aviso"] = "Listo, descartamos la página."
    return RedirectResponse(
        _continuar(sesion, documento, f"/digitalizacion/{documento.id}"), status_code=303
    )

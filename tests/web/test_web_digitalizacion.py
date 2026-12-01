import pytest
from sqlalchemy import func, select

from app.modelos import Adjunto, DocumentoHistorico, EventoAuditoria, UsuarioWeb
from app.nucleo.documentos import subir_documento
from app.nucleo.pdf import validar_pdf
from tests.web.conftest import csrf_de
from tests.web.test_web_adjuntos import PNG


def subir(cliente, archivos=None, residente_id=2, **datos):
    pagina = cliente.get(f'/digitalizacion?residente_id={residente_id}')
    return cliente.post('/digitalizacion', data={
        'csrf': csrf_de(pagina.text), 'residente_id': residente_id, 'confirmar_identidad': 'true',
        **datos,
    }, files=archivos or [('archivos', ('foto.png', PNG, 'image/png'))])


def test_carga_multiple_fecha_opcional_auditoria_y_notificacion_post_commit(cliente, entrar, sesion, fabrica_de_sesiones, acciones):
    class WorkerPrueba:
        llamadas = 0
        def despertar(self):
            self.llamadas += 1
            with fabrica_de_sesiones() as otra:
                assert otra.scalar(select(func.count()).select_from(DocumentoHistorico)) == 2
    worker = WorkerPrueba()
    cliente.app.state.worker_documentos = worker
    entrar('encargada_salud')
    respuesta = subir(cliente, [('archivos', ('uno.png', PNG)), ('archivos', ('dos.png', PNG))])
    assert respuesta.status_code == 200
    assert 'Estamos leyendo 2 páginas' in respuesta.text
    assert '0 de 2 listas' in respuesta.text
    documentos = list(sesion.scalars(select(DocumentoHistorico)))
    assert len(documentos) == 2
    assert all(d.estado == 'subido' and d.intentos == 0 and d.proximo_intento_en is None and d.fecha_original is None for d in documentos)
    assert all(sesion.get(Adjunto, d.adjunto_id).contenido == PNG for d in documentos)
    assert all(d.residente_id == 2 and d.subido_por is not None for d in documentos)
    assert worker.llamadas == 1
    assert acciones().count('documento_subido') == 2
    assert acciones().count('adjunto_subido') == 2


def test_carga_no_pide_fecha_ni_tipo_y_sin_worker_sigue_pendiente(cliente, entrar, sesion):
    entrar('encargada_salud')
    pagina = cliente.get('/digitalizacion?residente_id=2')
    assert 'name="fecha_original"' not in pagina.text
    assert 'name="tipo_documento"' not in pagina.text
    assert subir(cliente).status_code == 200
    documento = sesion.scalar(select(DocumentoHistorico))
    assert documento.fecha_original is None
    assert documento.tipo_documento is None and documento.estado == 'subido'
    adjunto = sesion.get(Adjunto, documento.adjunto_id)
    assert adjunto.fecha_emision == documento.fecha_original
    assert adjunto.tipo == 'documento_historico' and adjunto.atencion_id is None


@pytest.mark.parametrize('rol', ['directora', 'pediatra'])
def test_solo_encargada_puede_ver_subir_y_consultar_estados(cliente, entrar, csrf, rol):
    entrar(rol)
    token = csrf('/cuenta/password')
    assert cliente.get('/digitalizacion').status_code == 403
    assert cliente.get('/digitalizacion/estados?residente_id=2').status_code == 403
    respuesta = cliente.post('/digitalizacion', data={'csrf':token, 'residente_id':2, 'tipo_documento':'Examen', 'confirmar_identidad':'true'}, files={'archivos':('x.png', PNG)})
    assert respuesta.status_code == 403


def test_identidad_y_csrf(cliente, entrar, sesion):
    entrar('encargada_salud')
    assert 'name="archivos"' not in cliente.get('/digitalizacion').text
    assert subir(cliente, confirmar_identidad='false').status_code == 400
    pagina = cliente.get('/digitalizacion?residente_id=2')  # se mostró al residente 2
    assert cliente.post('/digitalizacion', data={
        'csrf': csrf_de(pagina.text), 'residente_id': 3, 'confirmar_identidad': 'true',
    }, files={'archivos': ('foto.png', PNG)}).status_code == 400
    assert subir(cliente, csrf='incorrecto').status_code == 403
    assert sesion.scalar(select(func.count()).select_from(DocumentoHistorico)) == 0
    sesion.commit()
    assert cliente.get('/digitalizacion?residente_id=999').status_code == 404


@pytest.mark.parametrize('contenido', [b'GIF89a no permitido', b'no es imagen', b''])
def test_lote_invalido_se_revierte_completo(cliente, entrar, sesion, contenido):
    entrar('encargada_salud')
    respuesta = subir(cliente, [('archivos', ('correcta.png', PNG)), ('archivos', ('falsa.png', contenido))])
    assert respuesta.status_code == 400
    assert sesion.scalar(select(func.count()).select_from(Adjunto)) == 0
    assert sesion.scalar(select(func.count()).select_from(DocumentoHistorico)) == 0
    assert sesion.scalar(select(EventoAuditoria).where(EventoAuditoria.accion == 'documento_subido')) is None


def test_limites_de_paginas_y_tamano_rechazan_carga_completa(cliente, entrar, sesion, monkeypatch, crear_pdf):
    entrar('encargada_salud')
    fotos = [('archivos', ('foto.png', PNG))]
    assert subir(cliente, fotos * 61).status_code == 400
    excede_paginas = subir(cliente, fotos + [('archivos', ('grande.pdf', crear_pdf(60)))])
    assert excede_paginas.status_code == 400 and '60 páginas' in excede_paginas.text
    monkeypatch.setattr('app.nucleo.documentos.MAXIMO_LOTE_BYTES', len(PNG))
    excede_tamano = subir(cliente, fotos * 2)
    assert excede_tamano.status_code == 400 and '45 MB' in excede_tamano.text
    assert sesion.scalar(select(func.count()).select_from(DocumentoHistorico)) == 0


def test_estados_reflejan_base_sin_filtrar_contenido_clinico(cliente, entrar, sesion):
    entrar('encargada_salud')
    subir(cliente)
    documento = sesion.scalar(select(DocumentoHistorico))
    documento.texto_leido = 'contenido clinico reservado'
    documento.ultimo_error = 'error con datos privados'
    for estado, etiqueta in [
        ('subido', 'En espera de lectura'), ('leido', 'En espera de lectura'),
        ('por_revisar', 'Lista para revisar'), ('incorporado', 'Guardada en la ficha'),
        ('error', 'No pudimos leerla'), ('descartado', 'Descartado'),
    ]:
        documento.estado = estado
        sesion.commit()
        respuesta = cliente.get('/digitalizacion/estados?residente_id=2')
        assert respuesta.json()['documentos'][0]['estado'] == etiqueta
        assert 'contenido clinico reservado' not in respuesta.text
        assert 'datos privados' not in respuesta.text
        assert 'intentos' not in respuesta.text
        assert respuesta.headers['cache-control'] == 'no-store, private'
    assert cliente.get('/digitalizacion/estados?residente_id=3').json()['documentos'] == []
    assert 'setTimeout(actualizar, 5000)' in cliente.get('/digitalizacion?residente_id=2&revisar=1').text
    cliente.cookies.clear()
    assert cliente.get('/digitalizacion/estados?residente_id=2', follow_redirects=False).status_code == 303


def test_worker_caido_no_pierde_documento(cliente, entrar, sesion):
    class WorkerCaido:
        def despertar(self):
            raise RuntimeError('fallo ficticio')
    cliente.app.state.worker_documentos = WorkerCaido()
    entrar('encargada_salud')
    assert subir(cliente).status_code == 200
    assert sesion.scalar(select(DocumentoHistorico)).estado == 'subido'


def test_servicio_no_autoriza_directora(sesion, datos_demo):
    directora = sesion.scalar(select(UsuarioWeb).where(UsuarioWeb.usuario == 'directora'))
    with pytest.raises(PermissionError):
        subir_documento(sesion, 2, PNG, 'foto.png', 'Registro', directora)


def test_lote_pdf_e_imagen_se_guarda_para_procesamiento(cliente, entrar, sesion, crear_pdf):
    pdf = crear_pdf()
    entrar('encargada_salud')
    respuesta = subir(cliente, [
        ('archivos', ('informe.pdf', pdf, 'application/pdf')),
        ('archivos', ('foto.png', PNG, 'image/png')),
    ])
    assert respuesta.status_code == 200
    documentos = list(sesion.scalars(select(DocumentoHistorico)))
    assert len(documentos) == 2
    assert all(d.estado == 'subido' for d in documentos)
    assert {sesion.get(Adjunto, d.adjunto_id).contenido for d in documentos} == {pdf, PNG}


def test_pdf_de_varias_paginas_se_separa_y_conserva_procedencia(cliente, entrar, sesion, crear_pdf):
    entrar('encargada_salud')
    respuesta = subir(cliente, [
        ('archivos', ('foto.png', PNG, 'image/png')),
        ('archivos', ('varias.pdf', crear_pdf(2), 'application/pdf')),
    ])
    assert respuesta.status_code == 200
    assert '0 de 3 listas' in respuesta.text
    documentos = list(sesion.scalars(select(DocumentoHistorico).order_by(DocumentoHistorico.id)))
    assert len(documentos) == 3
    assert all(d.residente_id == 2 for d in documentos)
    adjuntos = [sesion.get(Adjunto, documento.adjunto_id) for documento in documentos]
    assert [adjunto.nombre_archivo for adjunto in adjuntos] == ['foto.png', 'varias.pdf', 'varias.pdf']
    for adjunto in adjuntos[1:]:
        validar_pdf(adjunto.contenido)
    eventos = list(sesion.scalars(
        select(EventoAuditoria).where(EventoAuditoria.accion == 'documento_subido')
        .order_by(EventoAuditoria.id)
    ))
    assert [evento.detalle['numero_pagina'] for evento in eventos] == [1, 1, 2]
    assert len({evento.detalle['lote_id'] for evento in eventos}) == 1
    assert all('varias.pdf' not in str(evento.detalle) for evento in eventos)


def test_permite_carga_de_60_paginas(cliente, entrar, sesion, crear_pdf):
    entrar('encargada_salud')
    respuesta = subir(cliente, [('archivos', ('carpeta.pdf', crear_pdf(60)))])
    assert respuesta.status_code == 200
    assert '0 de 60 listas' in respuesta.text
    assert sesion.scalar(select(func.count()).select_from(DocumentoHistorico)) == 60

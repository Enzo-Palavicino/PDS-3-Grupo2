"""Inicio por rol (E6-01) y lista del día (formato de E7-02 #59)."""

import re
from datetime import date, time

import pytest

from app.nucleo.lista_del_dia import ItemDelDia, TipoItem, ordenar
from app.web.inicio import fecha_larga
from tests.web.test_web_fichas import emilia, sin_firmar  # noqa: F401  (fixtures)
from tests.web.test_web_revision_documentos import documento  # noqa: F401  (fixture)


def _acciones(html: str) -> list[str]:
    bloque = re.search(r'<nav class="acciones-grandes"[^>]*>(.*?)</nav>', html, re.DOTALL)
    return re.findall(r'href="([^"]+)"', bloque.group(1))


def _tareas(html: str) -> list[tuple[str, str]]:
    """(enlace, frase) de cada fila de la lista del día."""
    return [
        (enlace, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", frase)).strip())
        for enlace, frase in re.findall(
            r'<a class="tarea[^"]*" href="([^"]+)">.*?<span class="tarea__frase">(.*?)</span>',
            html,
            re.DOTALL,
        )
    ]


def test_el_inicio_exige_iniciar_sesion(cliente):
    respuesta = cliente.get("/inicio", follow_redirects=False)
    assert respuesta.status_code == 303
    assert respuesta.headers["location"] == "/login?siguiente=/inicio"


@pytest.mark.parametrize("cuenta", ["directora", "encargada_salud", "pediatra"])
def test_todos_llegan_al_inicio_y_el_menu_y_el_logo_llevan_ahi(cliente, entrar, cuenta):
    assert entrar(cuenta).headers["location"] == "/inicio"
    html = cliente.get("/inicio").text
    assert "¿Qué necesitas hacer hoy?" in html
    assert '<a class="brand" href="/inicio">' in html
    assert re.search(r'<a class="app-nav__link" href="/inicio" aria-current="page">', html)


@pytest.mark.parametrize(
    "cuenta,acciones",
    [
        ("encargada_salud", ["/residentes", "/digitalizacion"]),
        ("pediatra", ["/residentes", "/residentes", "/borradores"]),
        ("directora", ["/residentes", "/profesionales"]),
    ],
)
def test_acciones_grandes_de_cada_rol(cliente, entrar, cuenta, acciones):
    entrar(cuenta)
    html = cliente.get("/inicio").text
    assert _acciones(html) == acciones
    assert "Buscar niño o niña" in html


@pytest.mark.parametrize("cuenta", ["directora", "encargada_salud", "pediatra"])
def test_sin_pendientes_dice_todo_al_dia(cliente, entrar, cuenta):
    entrar(cuenta)
    html = cliente.get("/inicio").text
    assert "Todo al día" in html
    assert _tareas(html) == []


def test_la_profesional_ve_lo_que_falta_firmar(cliente, entrar, sin_firmar, crear_borrador):  # noqa: F811
    crear_borrador("pediatra")
    crear_borrador("pediatra")
    entrar("pediatra")
    tareas = _tareas(cliente.get("/inicio").text)
    assert (f"/atenciones/{sin_firmar.id}/firmar", "Firmar la atención de Emi") in tareas
    assert ("/borradores", "2 mensajes por revisar y firmar") in tareas


def test_cada_profesional_ve_solo_lo_suyo(cliente, entrar, sin_firmar, crear_borrador):  # noqa: F811
    crear_borrador("nutricionista")
    entrar("kinesiologo")
    assert "Todo al día" in cliente.get("/inicio").text
    entrar("encargada_salud")  # la encargada no firma registros
    assert _tareas(cliente.get("/inicio").text) == []


def test_al_firmar_desaparece(cliente, entrar, sesion, sin_firmar):  # noqa: F811
    from app.nucleo.atenciones import firmar_atencion
    from tests.web.conftest import PASSWORD
    from tests.web.test_web_fichas import usuario

    firmar_atencion(sesion, sin_firmar, usuario(sesion, "pediatra"), PASSWORD)
    sesion.commit()
    entrar("pediatra")
    assert "Todo al día" in cliente.get("/inicio").text


def test_la_encargada_ve_las_paginas_por_revisar(cliente, entrar, documento):  # noqa: F811
    entrar("encargada_salud")
    tareas = _tareas(cliente.get("/inicio").text)
    assert tareas == [(f"/digitalizacion/{documento.id}", "1 página de Emi lista para revisar")]
    entrar("pediatra")  # la profesional no revisa documentos
    assert "Todo al día" in cliente.get("/inicio").text


def test_orden_atrasado_con_hora_sin_hora_y_proximos():
    hoy = date(2026, 12, 2)
    items = [
        ItemDelDia(TipoItem.PAGINAS, "páginas", "/a", cantidad=3),
        ItemDelDia(TipoItem.HORA, "tarde", "/b", hora=time(16, 0)),
        ItemDelDia(TipoItem.HORA, "mañana próxima", "/c", hora=time(9, 0), fecha=date(2026, 12, 3)),
        ItemDelDia(TipoItem.CONTROL_ATRASADO, "atrasado", "/d", atrasado=True),
        ItemDelDia(TipoItem.HORA, "temprano", "/e", hora=time(8, 30)),
    ]
    assert [i.frase for i in ordenar(items, hoy)] == [
        "atrasado",
        "temprano",
        "tarde",
        "páginas",
        "mañana próxima",
    ]


def test_fecha_larga_en_castellano():
    assert fecha_larga(date(2026, 12, 2)) == "miércoles 2 de diciembre"

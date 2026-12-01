"""Permisos y navegación de las secciones compartidas de la entrega 2."""

import re

import pytest


def test_las_secciones_nuevas_exigen_iniciar_sesion(cliente):
    for ruta in (
        "/residentes",
        "/profesionales",
        "/residentes/2",
        "/atenciones",
        "/adjuntos",
        "/digitalizacion",
    ):
        respuesta = cliente.get(ruta, follow_redirects=False)
        assert respuesta.status_code == 303
        assert respuesta.headers["location"] == f"/login?siguiente={ruta}"


@pytest.mark.parametrize(
    "cuenta,rutas",
    [
        (
            "directora",
            ["/residentes/2", "/atenciones", "/adjuntos", "/digitalizacion"],
        ),
        ("pediatra", ["/residentes/nuevo", "/profesionales", "/digitalizacion"]),
        ("encargada_salud", ["/profesionales"]),
    ],
)
def test_el_servidor_rechaza_las_secciones_de_otro_rol(cliente, entrar, cuenta, rutas):
    entrar(cuenta)
    for ruta in rutas:
        assert cliente.get(ruta).status_code == 403


@pytest.mark.parametrize("cuenta", ["encargada_salud", "pediatra"])
def test_las_secciones_pendientes_se_pueden_abrir_sin_ejecutar_servicios(
    cliente, entrar, cuenta
):
    entrar(cuenta)
    rutas = ["/atenciones"]
    for ruta in rutas:
        respuesta = cliente.get(ruta)
        assert respuesta.status_code == 501
        assert "Disponible próximamente" in respuesta.text


def _cabecera(html: str) -> str:
    """La cabecera y la barra del celular, sin los estilos del <head>."""
    return html.split('<header class="app-header">')[1].split("</main>")[0].split("<main")[0]


def _enlaces(html: str, etiqueta: str) -> list[str]:
    """Rutas de los enlaces del bloque con ese aria-label (la nav principal, la barra del celular
    o un grupo del menú de la cuenta)."""
    bloque = re.search(
        rf'<(nav|ul)\b[^>]*aria-label(?:ledby)?="{etiqueta}"[^>]*>(.*?)</\1>', html, re.DOTALL
    )
    assert bloque, f"no se encontró el bloque {etiqueta}"
    return re.findall(r'href="([^"]+)"', bloque.group(2))


@pytest.mark.parametrize(
    "cuenta,secciones,administracion,mi_cuenta",
    [
        (
            "directora",
            ["/vinculos", "/residentes"],
            ["/profesionales", "/vinculos"],
            ["/cuenta/password"],
        ),
        (
            "encargada_salud",
            ["/borradores", "/residentes", "/digitalizacion"],
            None,
            ["/cuenta/password"],
        ),
        ("pediatra", ["/borradores", "/residentes"], None, ["/cuenta/password", "/cuenta/timbre"]),
    ],
)
def test_el_menu_muestra_las_secciones_de_cada_rol(
    cliente, entrar, cuenta, secciones, administracion, mi_cuenta
):
    html = cliente.get(entrar(cuenta).headers["location"]).text
    # Las mismas secciones arriba y en la barra del celular, en el mismo orden.
    assert _enlaces(html, "Principal") == secciones
    assert _enlaces(html, "Secciones") == secciones
    if administracion:
        assert _enlaces(html, "menu-administracion") == administracion
    else:
        assert 'id="menu-administracion"' not in html
    assert _enlaces(html, "menu-mi-cuenta") == mi_cuenta
    assert 'action="/logout"' in html


@pytest.mark.parametrize("cuenta", ["directora", "encargada_salud", "pediatra"])
def test_el_menu_ya_no_lleva_a_las_paginas_que_salieron(cliente, entrar, cuenta):
    html = cliente.get(entrar(cuenta).headers["location"]).text
    cabecera = _cabecera(html)
    enlaces = re.findall(r'href="([^"]+)"', cabecera)
    for ruta in ("/atenciones", "/adjuntos"):
        assert ruta not in enlaces
    for texto in ("Vínculos", "Borradores", "Adjuntos", "Atenciones", "Residentes<"):
        assert texto not in cabecera


def test_el_menu_usa_los_nombres_de_la_casa(cliente, entrar):
    html = cliente.get(entrar("encargada_salud").headers["location"]).text
    cabecera = _cabecera(html)
    for texto in ("Inicio", "Niños y niñas", "Digitalizar", "Cerrar sesión"):
        assert texto in cabecera
    assert "Administrar residentes" not in cabecera  # ya está en «Niños y niñas» (E6-03)


def test_la_seccion_actual_queda_marcada(cliente, entrar):
    entrar("encargada_salud")
    html = cliente.get("/residentes/2").text
    actual = re.findall(
        r'<a class="app-nav__link" href="([^"]+)" aria-current="page">', html
    )
    assert actual == ["/residentes"]


def test_esconder_un_enlace_no_abre_la_ruta(cliente, entrar):
    # La pediatra no ve Digitalizar ni Administración, y el servidor igual se las niega.
    entrar("pediatra")
    for ruta in ("/digitalizacion", "/residentes/nuevo", "/profesionales", "/vinculos"):
        assert cliente.get(ruta).status_code == 403


def test_la_ficha_permite_subir_un_documento(cliente, entrar):
    entrar("encargada_salud")
    assert 'href="/adjuntos?residente_id=2"' in cliente.get("/residentes/2").text

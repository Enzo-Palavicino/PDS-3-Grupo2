"""Lista «Niños y niñas» (E6-03): una sola lista con buscador, sala y color, filtrada por rol."""

import re

import pytest


def _filas(html: str) -> list[str]:
    return re.findall(r'<li class="nino nino--[a-z_]+">(.*?)</li>', html, re.DOTALL)


def _nombres(html: str) -> list[str]:
    return [
        re.search(r'class="nino__nombre"><a href="[^"]+">([^<]+)</a>', fila).group(1)
        for fila in _filas(html)
    ]


def test_fichas_redirige_a_la_lista_unica(cliente, entrar):
    respuesta = cliente.get("/fichas", follow_redirects=False)
    assert respuesta.status_code == 303
    assert respuesta.headers["location"] == "/residentes"
    entrar("encargada_salud")
    assert "<h1" in cliente.get("/fichas").text and "Niños y niñas" in cliente.get("/fichas").text


@pytest.mark.parametrize(
    "cuenta,esperados",
    [
        ("encargada_salud", ["Tomás Díaz", "Tomás Rivas", "Martina Rojas", "Emilia Soto"]),
        ("directora", ["Tomás Díaz", "Tomás Rivas", "Martina Rojas", "Emilia Soto"]),
        ("pediatra", ["Tomás Rivas", "Emilia Soto"]),
    ],
)
def test_cada_rol_ve_a_quien_le_corresponde(cliente, entrar, cuenta, esperados):
    entrar(cuenta)
    assert _nombres(cliente.get("/residentes").text) == esperados


def test_la_profesional_no_ve_a_otros_ni_buscandolos(cliente, entrar):
    entrar("pediatra")
    html = cliente.get("/residentes", params={"buscar": "Martina"}).text
    assert _nombres(html) == []
    assert "Martina Rojas" not in html and "RES-03" not in html
    assert "0 de 2" in html


def test_busca_por_nombre_apodo_o_codigo(cliente, entrar):
    entrar("encargada_salud")
    assert _nombres(cliente.get("/residentes", params={"buscar": "emi"}).text) == [
        "Emilia Soto"
    ]
    assert _nombres(cliente.get("/residentes", params={"buscar": "RES-03"}).text) == [
        "Martina Rojas"
    ]
    # Apodo: Tomás Rivas es «Tomi».
    assert _nombres(cliente.get("/residentes", params={"buscar": "tomi"}).text) == [
        "Tomás Rivas"
    ]


def test_filtra_por_sala_y_muestra_su_color_con_el_nombre(cliente, entrar):
    entrar("encargada_salud")
    html = cliente.get("/residentes", params={"nivel": "sala_cuna_mayor"}).text
    filas = _filas(html)
    assert _nombres(html) == ["Martina Rojas"]
    assert '<li class="nino nino--sala_cuna_mayor">' in html
    # El color nunca va solo: la fila nombra la sala.
    assert "Sala cuna mayor" in filas[0]


def test_cada_fila_trae_iniciales_codigo_nacimiento_y_ver_ficha(cliente, entrar):
    entrar("encargada_salud")
    fila = next(
        f for f in _filas(cliente.get("/residentes").text) if "Emilia Soto" in f
    )
    assert 'class="nino__iniciales" aria-hidden="true">ES<' in fila
    assert "RES-02" in fila
    assert "Nació el" in fila
    assert re.search(r'href="/residentes/\d+">Ver ficha', fila)


def test_el_color_de_sala_no_es_el_rojo_de_los_errores(cliente, entrar):
    entrar("encargada_salud")
    html = cliente.get("/residentes").text
    sala = re.search(r"--color-sala-mayor:\s*(#[0-9A-Fa-f]{6})", html).group(1)
    error = re.search(r"--color-danger:\s*(#[0-9A-Fa-f]{6})", html).group(1)
    assert sala.lower() != error.lower()


@pytest.mark.parametrize(
    "cuenta,ve_registrar,ve_asignar,abre",
    [
        ("encargada_salud", True, True, "ficha"),
        ("directora", True, True, "datos"),
        ("pediatra", False, False, "ficha"),
    ],
)
def test_botones_segun_el_rol(cliente, entrar, cuenta, ve_registrar, ve_asignar, abre):
    entrar(cuenta)
    html = cliente.get("/residentes").text
    assert ('href="/residentes/nuevo"' in html) is ve_registrar
    assert ("/asignaciones" in html) is ve_asignar
    if abre == "datos":
        # La directora abre solo los datos: la ficha clínica le responde 403.
        assert "Ver datos" in html and ">Ver ficha" not in html
        assert re.search(r'class="nino__nombre"><a href="/residentes/\d+/editar"', html)
    else:
        assert ">Ver ficha" in html


def test_los_permisos_siguen_en_el_servidor(cliente, entrar):
    entrar("encargada_salud")
    martina = re.search(
        r'href="/residentes/(\d+)">Martina Rojas', cliente.get("/residentes").text
    ).group(1)
    entrar("pediatra")
    html = cliente.get("/residentes").text
    assert "Martina Rojas" not in html
    # Martina (RES-03) no es suya: su ficha y su edición le responden 403 aunque tenga la URL.
    assert cliente.get(f"/residentes/{martina}").status_code == 403
    assert cliente.get(f"/residentes/{martina}/editar").status_code == 403
    entrar("directora")
    assert cliente.get(f"/residentes/{martina}").status_code == 403

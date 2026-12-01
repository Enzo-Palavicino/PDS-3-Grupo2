"""Inicio de sesión, permisos por rol y protección CSRF de la plataforma web.

La sesión vive en una cookie firmada con SECRET_KEY: el navegador la guarda, pero no la puede
modificar. Solo lleva el id del usuario y el token CSRF.
"""

import hmac
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modelos import Rol, TipoActor, UsuarioWeb
from app.nucleo.auditoria import Accion, registrar_evento
from app.nucleo.profesionales import validar_password
from app.seguridad import hashear_password, verificar_password
from app.web.plantillas import pagina

router = APIRouter()

# Todos llegan al Inicio (E6-01), que muestra lo de cada rol. Se deja por rol para que el menú y
# _destino tengan un solo lugar donde cambiarlo.
PAGINA_INICIAL = {
    Rol.DIRECTORA: "/inicio",
    Rol.ENCARGADA_SALUD: "/inicio",
    Rol.PROFESIONAL: "/inicio",
}
# Secciones a las que se puede volver después de iniciar sesión, además del Inicio y la cuenta.
# Las demás le responderían 403 (como un borrador abierto por la directora).
SECCIONES_DEL_ROL = {
    Rol.DIRECTORA: ("/vinculos", "/profesionales"),
    Rol.ENCARGADA_SALUD: ("/borradores",),
    Rol.PROFESIONAL: ("/borradores",),
}


class SesionRequerida(Exception):
    """La página exige iniciar sesión. Se responde con una redirección a /login, que después
    vuelve a la página pedida."""

    def __init__(self, siguiente: str):
        self.siguiente = siguiente


def obtener_sesion_bd(request: Request) -> Iterator[Session]:
    with request.app.state.fabrica_de_sesiones() as sesion:
        yield sesion


SesionBD = Annotated[Session, Depends(obtener_sesion_bd)]


def verificar_csrf(request: Request, csrf: Annotated[str, Form()] = "") -> None:
    esperado = request.session.get("csrf", "")
    if not esperado or not hmac.compare_digest(csrf, esperado):
        raise HTTPException(
            403, "El formulario venció. Vuelve a cargar la página e inténtalo otra vez."
        )


def usuario_actual(request: Request, sesion: SesionBD) -> UsuarioWeb:
    usuario_id = request.session.get("usuario_id")
    usuario = sesion.get(UsuarioWeb, usuario_id) if usuario_id else None
    if usuario is None or not usuario.activo:
        raise SesionRequerida(request.url.path)
    return usuario


def exigir_rol(*roles: Rol):
    """Dependencia para una página que solo pueden ver ciertos roles."""

    def con_rol(usuario: Annotated[UsuarioWeb, Depends(usuario_actual)]) -> UsuarioWeb:
        if usuario.rol not in roles:
            raise HTTPException(403, "Tu rol no tiene acceso a esta página.")
        return usuario

    return con_rol


@router.get("/")
def inicio():
    return RedirectResponse("/login", status_code=303)


@router.get("/login")
def formulario_de_inicio(request: Request, sesion: SesionBD, siguiente: str = ""):
    usuario_id = request.session.get("usuario_id")
    usuario = sesion.get(UsuarioWeb, usuario_id) if usuario_id else None
    if usuario is not None and usuario.activo:
        return RedirectResponse(_destino(siguiente, usuario), status_code=303)
    return pagina(request, "login.html", siguiente=siguiente)


@router.post("/login", dependencies=[Depends(verificar_csrf)])
def iniciar_sesion(
    request: Request,
    sesion: SesionBD,
    usuario: Annotated[str, Form()],
    password: Annotated[str, Form()],
    siguiente: Annotated[str, Form()] = "",
):
    encontrado = sesion.scalar(
        select(UsuarioWeb).where(UsuarioWeb.usuario == usuario, UsuarioWeb.activo)
    )
    if encontrado is None or not verificar_password(password, encontrado.hash_password):
        registrar_evento(
            sesion,
            Accion.INICIO_SESION_FALLIDO,
            actor_tipo=TipoActor.SISTEMA,
            detalle={"usuario": usuario},
        )
        sesion.commit()
        return pagina(
            request,
            "login.html",
            status_code=401,
            siguiente=siguiente,
            error="Usuario o contraseña incorrectos.",
        )

    # Al iniciar sesión se parte con una sesión nueva: nadie puede reutilizar una cookie anterior.
    request.session.clear()
    request.session["usuario_id"] = encontrado.id
    registrar_evento(
        sesion,
        Accion.INICIO_SESION,
        actor_tipo=TipoActor.USUARIO,
        actor_id=encontrado.id,
    )
    sesion.commit()
    return RedirectResponse(_destino(siguiente, encontrado), status_code=303)


@router.post("/logout", dependencies=[Depends(verificar_csrf)])
def cerrar_sesion(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


def _destino(siguiente: str, usuario: UsuarioWeb) -> str:
    """A dónde ir después de iniciar sesión: a la página pedida si es de la sección del rol (las
    demás le responderían 403, como un enlace de borrador abierto por la directora) y, si no, a
    su página de inicio."""
    if usuario.rol in (Rol.DIRECTORA, Rol.ENCARGADA_SALUD) and (
        siguiente == "/residentes" or siguiente.startswith(("/residentes/", "/residentes?"))
    ):
        return siguiente
    # La lista «Niños y niñas» es de todos los roles (E6-03); el servidor la filtra.
    if siguiente == "/residentes" or siguiente.startswith("/residentes?"):
        return siguiente
    inicio = PAGINA_INICIAL[usuario.rol]
    # Como cada destino empieza con "/" y una letra, esto también impide redirigir a otro sitio.
    destinos = [inicio, "/cuenta/password", *SECCIONES_DEL_ROL[usuario.rol]]
    for destino in destinos:
        if siguiente == destino or siguiente.startswith((f"{destino}/", f"{destino}?")):
            return siguiente
    return inicio


UsuarioActual = Annotated[UsuarioWeb, Depends(usuario_actual)]


@router.get("/cuenta/password")
def formulario_password(request: Request, usuario: UsuarioActual):
    return pagina(request, "password.html", usuario=usuario)


@router.post("/cuenta/password", dependencies=[Depends(verificar_csrf)])
def cambiar_password(
    request: Request,
    sesion: SesionBD,
    usuario: UsuarioActual,
    actual: Annotated[str, Form()] = "",
    nueva: Annotated[str, Form()] = "",
    confirmacion: Annotated[str, Form()] = "",
):
    try:
        if not verificar_password(actual, usuario.hash_password):
            raise ValueError("La contraseña actual no es correcta.")
        validar_password(nueva)
        if nueva != confirmacion:
            raise ValueError("Las contraseñas nuevas no coinciden.")
        if nueva == actual:
            raise ValueError("Elige una contraseña distinta de la actual.")
    except ValueError as exc:
        return pagina(
            request, "password.html", usuario=usuario, error=str(exc), status_code=400
        )
    usuario.hash_password = hashear_password(nueva)
    registrar_evento(
        sesion,
        Accion.CONTRASENA_CAMBIADA,
        TipoActor.USUARIO,
        actor_id=usuario.id,
        entidad="usuario",
        entidad_id=usuario.id,
    )
    sesion.commit()
    request.session.clear()
    return RedirectResponse("/login", status_code=303)

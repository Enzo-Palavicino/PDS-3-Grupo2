"""Menú principal de la web (E6-02).

Cinco secciones con nombres de la casa: Inicio, Niños y niñas, Agenda, Digitalizar e Informes.
Cada rol ve solo las suyas. «Mi cuenta» y «Administración» van en el menú del usuario.

El menú solo orienta: cada ruta sigue verificando el rol en el servidor (`exigir_rol` y
`puede_ver_ficha`), así que esconder un enlace nunca reemplaza ese control.

Mientras no existan las páginas nuevas, cada sección apunta a la página actual equivalente:
Inicio (E6-01 #52) va a la página inicial del rol, y Agenda (E7-03 #60) e Informes (E8-01 #62)
no se muestran.
"""

from dataclasses import dataclass

from app.modelos import Rol


@dataclass(frozen=True)
class Enlace:
    ruta: str
    texto: str
    icono: str
    # Rutas que pertenecen a la sección: la marcan como la página actual en el menú.
    prefijos: tuple[str, ...] = ()
    # Solo la ruta exacta marca el enlace (no las páginas que cuelgan de ella).
    exacta: bool = False

    def actual(self, ruta: str) -> bool:
        if self.exacta:
            return ruta == self.ruta
        return any(
            ruta == prefijo or ruta.startswith((f"{prefijo}/", f"{prefijo}?"))
            for prefijo in (self.ruta, *self.prefijos)
        )


# La ficha de un niño, sus atenciones y sus documentos son parte de «Niños y niñas».
_PAGINAS_DE_LOS_NINOS = ("/residentes", "/atenciones", "/adjuntos")


def secciones(rol: str) -> list[Enlace]:
    """Secciones del menú principal (y de la barra inferior en el celular) para un rol."""
    # Import diferido: autenticacion importa las plantillas, que usan este módulo.
    from app.web.autenticacion import PAGINA_INICIAL

    enlaces = [Enlace(PAGINA_INICIAL[Rol(rol)], "Inicio", "house")]
    if rol == Rol.DIRECTORA:
        # La directora ve a todos, solo sus datos (la ficha clínica le responde 403).
        enlaces.append(Enlace("/residentes", "Niños y niñas", "users"))
    else:
        # La profesional ve solo a sus asignados: lo filtra /fichas en el servidor.
        enlaces.append(Enlace("/fichas", "Niños y niñas", "users", _PAGINAS_DE_LOS_NINOS))
    if rol == Rol.ENCARGADA_SALUD:
        enlaces.append(Enlace("/digitalizacion", "Digitalizar", "scan-text"))
    return enlaces


def administracion(rol: str) -> list[Enlace]:
    """Enlaces de «Administración» en el menú del usuario."""
    if rol == Rol.DIRECTORA:
        return [
            Enlace("/profesionales", "Profesionales", "stethoscope"),
            Enlace("/vinculos", "Conectar WhatsApp o Telegram", "link"),
        ]
    if rol == Rol.ENCARGADA_SALUD:
        # Hasta que E6-03 #54 junte Residentes y Fichas en una sola lista.
        # La ficha (/residentes/<id>) es de «Niños y niñas»: solo la lista marca este enlace.
        return [Enlace("/residentes", "Administrar residentes", "users", exacta=True)]
    return []


def mi_cuenta(rol: str) -> list[Enlace]:
    """Enlaces de «Mi cuenta» en el menú del usuario. Cerrar sesión va aparte (es un POST)."""
    enlaces = [Enlace("/cuenta/password", "Cambiar mi contraseña", "lock")]
    if rol == Rol.PROFESIONAL:
        enlaces.append(Enlace("/cuenta/timbre", "Mi timbre", "user"))
    return enlaces


def iniciales(usuario: str) -> str:
    """Dos letras para el avatar: «encargada_salud» → «ES», «pediatra» → «PE»."""
    partes = [parte for parte in usuario.replace(".", "_").replace("-", "_").split("_") if parte]
    if len(partes) >= 2:
        return (partes[0][0] + partes[1][0]).upper()
    return (partes[0][:2] if partes else "?").upper()

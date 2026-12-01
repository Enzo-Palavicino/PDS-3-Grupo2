"""Validación, separación y rasterización local de PDF históricos."""

from collections.abc import Iterator
from contextlib import closing
from io import BytesIO
from math import isfinite
from threading import Lock

import pypdfium2 as pdfium

from app.nucleo.adjuntos import ArchivoNoPermitido

# PDFium no admite llamadas simultáneas, ni siquiera sobre documentos diferentes.
_PDFIUM = Lock()
MAXIMO_LADO_PIXELES = 2000


def _exigir_una_pagina(pdf: pdfium.PdfDocument) -> None:
    if len(pdf) != 1:
        raise ArchivoNoPermitido(
            "La digitalización admite PDF de una sola página. "
            "Separa las fichas en archivos individuales."
        )


def validar_pdf(contenido: bytes) -> None:
    try:
        with _PDFIUM, pdfium.PdfDocument(contenido) as pdf:
            _exigir_una_pagina(pdf)
    except pdfium.PdfiumError:
        raise ArchivoNoPermitido(
            "No se pudo abrir el PDF. Debe ser válido y no estar protegido con contraseña."
        ) from None


def paginas_del_pdf(contenido: bytes, maximo_paginas: int) -> Iterator[bytes]:
    """Separa el PDF conservando el orden y devuelve cada página como un PDF independiente."""
    try:
        with _PDFIUM:
            pdf = pdfium.PdfDocument(contenido)
        try:
            with _PDFIUM:
                cantidad = len(pdf)
            if not cantidad:
                raise ArchivoNoPermitido("El PDF no tiene páginas. Elige otro archivo.")
            if cantidad > maximo_paginas:
                raise ArchivoNoPermitido(
                    "La carga supera las 60 páginas. Divide el PDF o sube los archivos en partes."
                )
            if cantidad == 1:
                yield contenido
                return
            for indice in range(cantidad):
                with _PDFIUM, pdfium.PdfDocument.new() as pagina:
                    pagina.import_pages(pdf, pages=[indice])
                    salida = BytesIO()
                    pagina.save(salida)
                yield salida.getvalue()
        finally:
            with _PDFIUM:
                pdf.close()
    except pdfium.PdfiumError:
        raise ArchivoNoPermitido(
            "No pudimos leer el PDF. Ábrelo sin contraseña y vuelve a guardarlo antes de subirlo."
        ) from None


def imagen_del_pdf(contenido: bytes) -> bytes:
    """Devuelve un PNG en memoria, sin modificar ni escribir el original."""
    try:
        with _PDFIUM, pdfium.PdfDocument(contenido) as pdf:
            _exigir_una_pagina(pdf)
            with closing(pdf[0]) as pagina:
                ancho, alto = pagina.get_size()
                if not all(isfinite(lado) and lado > 0 for lado in (ancho, alto)):
                    raise ArchivoNoPermitido("El PDF tiene dimensiones de página inválidas.")
                escala = min(2.0, MAXIMO_LADO_PIXELES / max(ancho, alto))
                with closing(pagina.render(scale=escala)) as bitmap, bitmap.to_pil() as imagen:
                    salida = BytesIO()
                    imagen.save(salida, format="PNG")
                    return salida.getvalue()
    except pdfium.PdfiumError:
        raise ArchivoNoPermitido("No se pudo convertir la página del PDF en una imagen.") from None

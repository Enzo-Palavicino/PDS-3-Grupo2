import json
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from app.modelos import Atencion, EventoAuditoria
from app.proveedores.llm.fake import ProveedorLLMFake

RUTA = "/residentes/2/resumen-ia"


@pytest.fixture(autouse=True)
def hoy_fijo(monkeypatch):
    monkeypatch.setattr("app.web.fichas.hoy_en_chile", lambda: date(2026, 12, 1))


def test_resumen_seudonimiza_cita_y_audita_solo_atenciones_firmadas(
    cliente, entrar, csrf, sesion,
):
    firmada = datetime(2026, 11, 15, tzinfo=UTC)
    vigente = Atencion(
        residente_id=2, estado="firmada", origen="web", fecha_atencion=date(2026, 11, 15),
        firmada_en=firmada, campos={"motivo": {
            "valor": "Control de Emilia Soto, correo ejemplo@example.com",
            "fragmento": "Evidencia literal que no se usa en el resumen",
        }},
    )
    descartadas = [
        Atencion(residente_id=residente_id, estado=estado, origen=origen, fecha_atencion=fecha,
                 firmada_en=firma, campos={"motivo": {"valor": "No enviar"}})
        for residente_id, estado, origen, fecha, firma in [
            (1, "firmada", "web", date(2026, 11, 15), firmada),
            (2, "firmada", "web", date(2026, 10, 31), firmada),
            (2, "firmada", "web", date(2026, 12, 2), firmada),
            (2, "borrador", "web", date(2026, 11, 15), None),
            (2, "firmada", "historico", date(2026, 11, 15), None),
        ]
    ]
    sesion.add_all([vigente, *descartadas])
    sesion.commit()
    llm = ProveedorLLMFake([json.dumps({"frases": [
        {"atencion_id": vigente.id, "texto": "Se realizó un control."},
        {"atencion_id": descartadas[0].id, "texto": "Cita ajena."},
    ]})])
    cliente.app.state.llm_resumen = llm
    entrar("nutricionista")
    respuesta = cliente.post(RUTA, data={"csrf": csrf("/residentes/2"), "periodo": "1"})

    assert respuesta.status_code == 200
    assert respuesta.headers["cache-control"] == "no-store, private"
    assert "Generado por IA: revisa el historial" in respuesta.text
    assert f'href="#atencion-{vigente.id}"' in respuesta.text
    assert "Se realizó un control." in respuesta.text
    assert "Cita ajena." not in respuesta.text
    assert "Se realizó un control." not in cliente.get("/residentes/2").text
    assert json.loads(llm.entradas[0]) == [{
        "atencion_id": vigente.id,
        "fecha": "2026-11-15",
        "corrige_a_id": None,
        "datos": {"motivo": {"valor": "Control de [RES-02], correo [EMAIL]"}},
    }]
    evento = sesion.scalar(select(EventoAuditoria).where(
        EventoAuditoria.accion == "resumen_generado"
    ))
    assert evento.entidad_id == "2" and evento.detalle == {"meses": 1}


def test_resumen_sin_atenciones_o_fuera_de_permisos_no_llama_a_la_ia(cliente, entrar, csrf):
    llm = ProveedorLLMFake()
    cliente.app.state.llm_resumen = llm
    entrar("encargada_salud")
    datos = {"csrf": csrf("/residentes/2"), "periodo": "3"}
    assert "No hay atenciones firmadas" in cliente.post(RUTA, data=datos).text
    assert cliente.post(RUTA, data=datos | {"csrf": "invalido"}).status_code == 403
    assert cliente.post(RUTA, data=datos | {"periodo": "6"}).status_code == 422
    entrar("nutricionista")
    datos["csrf"] = csrf("/residentes/2")
    assert cliente.post("/residentes/1/resumen-ia", data=datos).status_code == 403
    entrar("directora")
    datos["csrf"] = csrf("/cuenta/password")
    assert cliente.post(RUTA, data=datos).status_code == 403
    assert llm.entradas == []


def test_resumen_tres_meses_falla_sin_afectar_la_ficha(cliente, entrar, csrf, sesion, acciones):
    class ProveedorLento(ProveedorLLMFake):
        def generar_json(self, instrucciones, entrada, esquema):
            self.entradas.append(entrada)
            raise TimeoutError

    atencion = Atencion(
        residente_id=2, estado="firmada", origen="web", fecha_atencion=date(2026, 9, 1),
        firmada_en=datetime(2026, 9, 1, tzinfo=UTC), campos={},
    )
    sesion.add(atencion)
    sesion.commit()
    llm = ProveedorLento()
    cliente.app.state.llm_resumen = llm
    entrar("encargada_salud")
    respuesta = cliente.post(RUTA, data={"csrf": csrf("/residentes/2"), "periodo": "3"})

    assert respuesta.status_code == 200
    assert "Intenta de nuevo o consulta el historial" in respuesta.text
    assert f'id="atencion-{atencion.id}"' in respuesta.text
    assert len(llm.entradas) == 1
    assert "resumen_generado" not in acciones()

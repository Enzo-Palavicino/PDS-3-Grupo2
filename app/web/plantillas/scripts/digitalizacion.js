(() => {
  "use strict";
  const seccion = document.querySelector("[data-estados]");
  const barra = document.getElementById("dig-barra");
  if (!seccion || !barra || document.getElementById("dig-leyendo").hidden) return;

  const leyendo = document.getElementById("dig-leyendo");
  const tiempo = document.getElementById("dig-tiempo");
  const listas = document.getElementById("dig-listas");
  const errores = document.getElementById("dig-errores");
  const revisar = document.getElementById("dig-revisar");
  const actualizarEnlace = document.getElementById("dig-actualizar");
  const completada = document.getElementById("dig-completada");
  const filas = new Map([...seccion.querySelectorAll("[data-pagina-id]")]
    .map(fila => [Number(fila.dataset.paginaId), fila]));

  function mostrar(documentos, avance) {
    leyendo.hidden = !avance.leyendo;
    if (avance.leyendo) {
      const unidad = avance.leyendo === 1 ? "página" : "páginas";
      tiempo.textContent = `Estamos leyendo ${avance.leyendo} ${unidad} (${avance.duracion}).`;
    }
    barra.value = avance.listas;
    const progreso = `${avance.listas} de ${avance.total} listas`;
    if (listas.textContent !== progreso) listas.textContent = progreso;
    errores.hidden = !avance.errores;
    if (avance.errores) {
      errores.textContent = avance.errores === 1
        ? "1 página quedó sin lectura. Puedes revisar el original."
        : `${avance.errores} páginas quedaron sin lectura. Puedes revisar los originales.`;
    }
    revisar.hidden = !avance.primera;
    if (avance.primera) revisar.href = `/digitalizacion/${avance.primera}`;
    if (actualizarEnlace) actualizarEnlace.hidden = !avance.leyendo;
    completada.hidden = Boolean(avance.primera || avance.leyendo);
    for (const pagina of documentos) {
      const fila = filas.get(pagina.id);
      if (!fila) continue;
      fila.querySelector("[data-estado]").textContent = pagina.estado;
      const enlace = fila.querySelector("[data-ver]");
      enlace.hidden = pagina.leyendo;
      enlace.textContent = pagina.revisable ? "Revisar página" : "Ver página";
    }
  }

  async function actualizar() {
    try {
      const respuesta = await fetch(seccion.dataset.estados, { cache: "no-store" });
      if (respuesta.redirected || [403, 404].includes(respuesta.status)) return;
      if (respuesta.ok) {
        const { documentos, avance } = await respuesta.json();
        mostrar(documentos, avance);
        if (!avance.leyendo) return;
      }
    } catch {
      // Si falla la red, el enlace para actualizar sigue disponible.
    }
    setTimeout(actualizar, 5000);
  }

  setTimeout(actualizar, 5000);
})();

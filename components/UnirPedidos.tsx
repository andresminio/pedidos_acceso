"use client";

// "Unir con otro pedido" — vive dentro del detalle de un pedido en
// Ingresados (encabezado de la línea de tiempo). Une dos pedidos que en
// realidad son la misma secuencia de mails y deja uno solo:
//   * Queda siempre el pedido MÁS VIEJO, sin importar desde cuál se inicie.
//   * Los mails y eventos del otro pasan a la línea de tiempo del que
//     queda, intercalados por fecha y hora.
//   * Si estado / subestado / fecha de respuesta no coinciden, se pide
//     elegir en un pop-up antes de unir.
// El trabajo pesado lo hace la función SQL fusionar_pedidos (ver
// supabase/migration_fusionar_pedidos.sql), en una sola transacción.

import { useEffect, useMemo, useState } from "react";
import { supabase } from "@/lib/supabase";
import { fechaCorta } from "@/lib/fechas";
import { coincideBusqueda, palabrasBusqueda } from "@/lib/texto";
import type { Solicitud } from "@/lib/types";

const MAX_RESULTADOS = 8;

// Mismo criterio que la función SQL: fecha más vieja; si empatan, el que
// se cargó primero; y como último desempate, el id.
function ordenarPorAntiguedad(a: Solicitud, b: Solicitud): [Solicitud, Solicitud] {
  const clave = (s: Solicitud) => `${s.fecha}|${s.created_at}|${s.id}`;
  return clave(a) <= clave(b) ? [a, b] : [b, a];
}

interface Cierre {
  estado: string;
  subestado: string | null;
  fecha_respuesta: string | null;
}

function cierreDe(s: Solicitud): Cierre {
  return {
    estado: s.estado,
    subestado: s.subestado || null,
    fecha_respuesta: s.fecha_respuesta || null,
  };
}

function mismoCierre(a: Cierre, b: Cierre): boolean {
  return (
    a.estado === b.estado &&
    a.subestado === b.subestado &&
    a.fecha_respuesta === b.fecha_respuesta
  );
}

export default function UnirPedidos({
  row,
  todos,
  onCancelar,
  onUnido,
}: {
  row: Solicitud;
  // Todos los pedidos ya cargados en Ingresados: se busca acá mismo (sin
  // ir a la base), por solicitante o tema, sin acentos y por palabras.
  todos: Solicitud[];
  onCancelar: () => void;
  onUnido: (idQueQueda: string) => void;
}) {
  const [termino, setTermino] = useState(row.nombre_solicitante);
  const [seleccionado, setSeleccionado] = useState<Solicitud | null>(null);
  const [conteo, setConteo] = useState<{ mails: number; eventos: number } | null>(null);
  const [eligiendoCierre, setEligiendoCierre] = useState(false);
  const [uniendo, setUniendo] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const resultados = useMemo(() => {
    const palabras = palabrasBusqueda(termino);
    if (palabras.length === 0) return [];
    return todos
      .filter((p) => p.id !== row.id)
      .filter((p) => coincideBusqueda(palabras, [p.nombre_solicitante, p.solicitud]))
      .slice(0, MAX_RESULTADOS);
  }, [termino, todos, row.id]);

  const par = seleccionado ? ordenarPorAntiguedad(row, seleccionado) : null;
  const principal = par?.[0] ?? null;
  const secundario = par?.[1] ?? null;
  const hayConflicto =
    !!principal && !!secundario && !mismoCierre(cierreDe(principal), cierreDe(secundario));

  // Cuántos mails y eventos se suman al que queda (vista previa).
  useEffect(() => {
    setConteo(null);
    if (!secundario) return;
    let cancelado = false;
    Promise.all([
      supabase
        .from("candidatos_correo")
        .select("id", { count: "exact", head: true })
        .eq("pedido_id", secundario.id),
      supabase
        .from("pedido_eventos")
        .select("id", { count: "exact", head: true })
        .eq("pedido_id", secundario.id),
    ]).then(([mails, eventos]) => {
      if (!cancelado) setConteo({ mails: mails.count ?? 0, eventos: eventos.count ?? 0 });
    });
    return () => {
      cancelado = true;
    };
  }, [secundario?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  async function unir(cierre: Cierre) {
    if (!principal || !secundario) return;
    setUniendo(true);
    setError(null);
    const { data, error } = await supabase.rpc("fusionar_pedidos", {
      p_pedido_a: principal.id,
      p_pedido_b: secundario.id,
      p_estado: cierre.estado,
      p_subestado: cierre.subestado,
      p_fecha_respuesta: cierre.fecha_respuesta,
    });
    setUniendo(false);
    if (error) {
      setError(error.message);
      return;
    }
    setEligiendoCierre(false);
    onUnido((data as string) ?? principal.id);
  }

  function handleUnir() {
    if (!principal) return;
    if (hayConflicto) setEligiendoCierre(true);
    else unir(cierreDe(principal));
  }

  const describir = (s: Solicitud) =>
    `${s.nombre_solicitante} del ${fechaCorta(s.fecha)}${s.id === row.id ? " (este)" : ""}`;

  return (
    <div className="mb-4 rounded-md border border-[var(--border)] p-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-[var(--muted-3)]">
          Buscá el otro pedido de la misma secuencia (por solicitante o tema)
        </p>
        <button
          type="button"
          onClick={onCancelar}
          disabled={uniendo}
          className="text-xs text-[var(--muted)] hover:text-[var(--fg-soft)]"
        >
          Cancelar
        </button>
      </div>

      <input
        autoFocus
        className="input mt-2 w-full max-w-md"
        value={termino}
        onChange={(e) => {
          setTermino(e.target.value);
          setSeleccionado(null);
        }}
        placeholder="Buscar por solicitante o tema…"
      />

      {palabrasBusqueda(termino).length > 0 && resultados.length === 0 && (
        <p className="mt-2 text-xs text-[var(--muted-3)]">No se encontraron otros pedidos.</p>
      )}

      {resultados.length > 0 && (
        <div className="mt-2 flex flex-col gap-1">
          {resultados.map((p) => (
            <button
              key={p.id}
              type="button"
              onClick={() => setSeleccionado(p)}
              className={`rounded-md border px-3 py-2 text-left text-xs ${
                seleccionado?.id === p.id
                  ? "border-[var(--accent)] bg-[var(--accent-soft-bg)] text-[var(--accent-soft-text)]"
                  : "border-[var(--border)] text-[var(--muted-2)] hover:bg-[var(--surface-2)]"
              }`}
            >
              <span className="font-medium">{p.nombre_solicitante}</span>
              {" · "}
              {fechaCorta(p.fecha)} · {p.estado}
              <span className="block truncate text-[var(--muted-3)]">{p.solicitud}</span>
            </button>
          ))}
        </div>
      )}

      {principal && secundario && (
        <div className="mt-3 rounded-md bg-[var(--surface-2)] p-3 text-xs text-[var(--muted-2)]">
          <p>
            Queda el pedido de <span className="font-medium">{describir(principal)}</span>.
          </p>
          <p className="mt-1">
            Se le suman{" "}
            {conteo
              ? `${conteo.mails} mail${conteo.mails === 1 ? "" : "s"} y ${conteo.eventos} evento${conteo.eventos === 1 ? "" : "s"}`
              : "los mails y eventos"}{" "}
            del pedido de {describir(secundario)}, ordenados por fecha en la línea de tiempo.
          </p>
          <p className="mt-1">
            El pedido de {describir(secundario)} se elimina (también de la planilla).
          </p>
          {hayConflicto && (
            <p className="mt-1 text-[var(--danger-text)]">
              Los dos pedidos tienen distinto estado, subestado o fecha de respuesta: al unir vas a
              elegir cuál queda.
            </p>
          )}
          <p className="mt-1 text-[var(--muted-3)]">
            Los cambios sin guardar de este formulario se descartan.
          </p>
          {error && <p className="mt-2 text-[var(--danger-text)]">{error}</p>}
          <button
            type="button"
            disabled={uniendo}
            onClick={handleUnir}
            className="mt-3 rounded-md bg-[var(--accent)] px-3 py-1.5 text-sm text-white hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {uniendo ? "Uniendo…" : "Unir pedidos"}
          </button>
        </div>
      )}

      {eligiendoCierre && principal && secundario && (
        <PopupCierre
          opciones={[principal, secundario]}
          describir={describir}
          uniendo={uniendo}
          error={error}
          onElegir={(s) => unir(cierreDe(s))}
          onCerrar={() => setEligiendoCierre(false)}
        />
      )}
    </div>
  );
}

// Pop-up de desambiguación: los dos pedidos no coinciden en el cierre
// (estado / subestado / fecha de respuesta) y hay que elegir cuál queda.
// Los tres datos van juntos: son una sola decisión.
function PopupCierre({
  opciones,
  describir,
  uniendo,
  error,
  onElegir,
  onCerrar,
}: {
  opciones: [Solicitud, Solicitud];
  describir: (s: Solicitud) => string;
  uniendo: boolean;
  error: string | null;
  onElegir: (s: Solicitud) => void;
  onCerrar: () => void;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={() => !uniendo && onCerrar()}
    >
      <div
        className="w-full max-w-2xl rounded-lg border border-[var(--border)] bg-[var(--card)] p-4 shadow-lg"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-start justify-between gap-2">
          <div>
            <h4 className="font-semibold text-[var(--foreground)]">¿Con qué estado queda?</h4>
            <p className="text-xs text-[var(--muted-3)]">
              Los pedidos no coinciden en estado, subestado o fecha de respuesta. Elegí cuál
              conservar.
            </p>
          </div>
          <button
            type="button"
            onClick={onCerrar}
            disabled={uniendo}
            className="text-[var(--muted)] hover:text-[var(--fg-soft)]"
          >
            ✕
          </button>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          {opciones.map((s) => (
            <div key={s.id} className="flex flex-col rounded-md border border-[var(--border)] p-3 text-sm">
              <p className="text-xs text-[var(--muted-3)]">Pedido de {describir(s)}</p>
              <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[var(--muted-2)]">
                <dt className="text-[var(--muted-3)]">Estado</dt>
                <dd className="font-medium">{s.estado}</dd>
                <dt className="text-[var(--muted-3)]">Subestado</dt>
                <dd>{s.subestado || "—"}</dd>
                <dt className="text-[var(--muted-3)]">F. respuesta</dt>
                <dd>{fechaCorta(s.fecha_respuesta)}</dd>
              </dl>
              <button
                type="button"
                disabled={uniendo}
                onClick={() => onElegir(s)}
                className="mt-3 rounded-md bg-[var(--accent)] px-3 py-1.5 text-sm text-white hover:bg-[var(--accent-hover)] disabled:opacity-50"
              >
                {uniendo ? "Uniendo…" : "Usar este y unir"}
              </button>
            </div>
          ))}
        </div>
        {error && <p className="mt-3 text-xs text-[var(--danger-text)]">{error}</p>}
      </div>
    </div>
  );
}

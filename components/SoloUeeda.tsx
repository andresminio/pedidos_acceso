"use client";

import type { ReactNode } from "react";
import { useAuth } from "@/lib/auth";

// Envuelve contenido que solo debe ver el equipo de UEEDA (los que
// iniciaron sesión — el login es único de UEEDA, ver lib/auth.tsx). Para
// el resto muestra un aviso en lugar del contenido.
//
// Ojo: esto es solo de interfaz. La lectura de la base sigue siendo
// pública (RLS), así que no reemplaza una restricción real en Supabase.
export default function SoloUeeda({ children }: { children: ReactNode }) {
  const { isLoggedIn, cargando } = useAuth();

  // Mientras se recupera la sesión guardada no mostramos nada (evita el
  // parpadeo del aviso para quien sí está logueado).
  if (cargando) return null;

  if (!isLoggedIn) {
    return (
      <p className="rounded-lg border border-[var(--border)] bg-[var(--card)] px-4 py-6 text-center text-sm text-[var(--muted-3)] shadow-sm">
        Esta sección es solo para el equipo de UEEDA. Iniciá sesión con el
        botón del candado para verla.
      </p>
    );
  }

  return <>{children}</>;
}

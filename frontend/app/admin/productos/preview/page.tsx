"use client";

import { useEffect, useState } from "react";
import ProductoClient from "@/app/producto/[id]/ProductoClient";

export default function PreviewPage() {
  const [producto, setProducto] = useState<any>(null);

  const [bloqueHover, setBloqueHover] =
    useState<string | null>(null);

  const [seleccionado, setSeleccionado] =
    useState<string | null>(null);

  const [editorMode, setEditorMode] = useState(true);

  useEffect(() => {
    function onMessage(e: MessageEvent) {
      if (e.origin !== window.location.origin) return;
      if (e.source !== window.parent) return;

      if (e.data?.type === "PREVIEW_UPDATE") {
        setProducto(e.data.producto);
        setBloqueHover(e.data.bloqueHover ?? null);
        setSeleccionado(e.data.seleccionado ?? null);
        setEditorMode(e.data.editorMode ?? true);
      }
    }

    window.addEventListener("message", onMessage);

    window.parent.postMessage(
      { type: "PREVIEW_READY" },
      window.location.origin,
    );

    return () =>
      window.removeEventListener("message", onMessage);
  }, []);

  if (!producto) {
    return (
      <div className="flex items-center justify-center h-screen text-gray-400 text-sm">
        Cargando vista previa...
      </div>
    );
  }

  return (
    <ProductoClient
      producto={producto}
      previewMode
      editorMode={editorMode}
      bloqueHover={bloqueHover}
      seleccionado={seleccionado}
    />
  );
}
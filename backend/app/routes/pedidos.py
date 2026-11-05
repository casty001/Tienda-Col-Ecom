import hashlib
import os
import re
import secrets
import unicodedata

from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from google.api_core.exceptions import NotFound
from google.cloud import firestore
from pydantic import BaseModel, Field

from app.firebase import db

from app.utils.tiktok import enviar_place_order
from app.utils.meta import enviar_purchase_meta
from app.utils.email import enviar_correo_pedido

from app.utils.mensajes_whatsapp import (
    PLANTILLAS_POR_DEFECTO,
    cargar_plantillas,
    renderizar_plantilla,
    validar_plantilla,
)
from app.schemas.pedido import (
    PedidoCreate,
    PedidoDespacho
)

from app.dependencies.auth import (
    verificar_admin
)

from app.utils.blacklist import esta_en_blacklist, normalizar_telefono

router = APIRouter()
def normalizar_texto(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s.lower()).strip()

def telefono_busqueda(s: str) -> str:
    d = re.sub(r"\D", "", s or "")
    if d.startswith("593"):
        d = "0" + d[3:]
    elif d.startswith("9"):
        d = "0" + d
    return d
def generar_busqueda(nombre: str, telefono: str) -> list:
    tokens = set()

    # Nombre: prefijos de cada palabra (mínimo 2 letras): "juan" -> ju, jua, juan
    for palabra in normalizar_texto(nombre).split():
        for i in range(2, len(palabra) + 1):
            tokens.add(palabra[:i])

    # Teléfono: todos los fragmentos de 4+ dígitos, sin el 0 inicial
    d = telefono_busqueda(telefono)
    sub = d[1:] if d.startswith("0") else d
    for i in range(len(sub)):
        for j in range(i + 4, len(sub) + 1):
            tokens.add(sub[i:j])

    return sorted(tokens)
ESTADOS_VALIDOS = ["pendiente", "aceptado", "guia_enviada", "entregado", "cancelado"]

class ConfiguracionNotificaciones(BaseModel):
    extensionActiva: bool = False
    notificarAceptado: bool = False
    notificarGuia: bool = False

def leer_configuracion_notificaciones(transaction=None):
    ref = db.collection("configuracion").document("whatsapp")
    snap = ref.get(transaction=transaction)
    datos = snap.to_dict() or {}
    return {
        "extensionActiva": datos.get("extensionActiva") is True,
        "notificarAceptado": datos.get("notificarAceptado") is True,
        "notificarGuia": datos.get("notificarGuia") is True,
    }

def notificacion_permitida(config, tipo):
    if not config["extensionActiva"]:
        return False
    if tipo == "aceptado":
        return config["notificarAceptado"]
    if tipo == "guia_enviada":
        return config["notificarGuia"]
    return False

def _limpiar_none(obj):
    if isinstance(obj, dict):
        return {k: _limpiar_none(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_limpiar_none(v) for v in obj]
    return obj

@router.post("/")
def crear_pedido(pedido: PedidoCreate, request: Request):
    data = pedido.model_dump()
    data["estado"] = "pendiente"

    hora_colombia = datetime.utcnow() - timedelta(hours=5)
    data["creadoEn"] = hora_colombia.isoformat()

    bloqueado = esta_en_blacklist(data.get("telefono", ""))
    data["blacklisted"] = bloqueado
    data["estado"] = "cancelado" if bloqueado else "pendiente"

    data_firestore = {
        **data,
        "nombreLower": normalizar_texto(data.get("nombre", "")),
        "telefonoNormalizado": normalizar_telefono(data.get("telefono", "")),
        "telefonoBusqueda": telefono_busqueda(data.get("telefono", "")),
        "busqueda": generar_busqueda(data.get("nombre", ""), data.get("telefono", "")),
    }
    data_firestore = _limpiar_none(data_firestore)

    ref = db.collection("pedidos").add(data_firestore)
    pedido_id = ref[1].id

    request_meta = {
        "ip": request.client.host if request.client else None,
        "user_agent": request.headers.get("user-agent"),
    }

    if not bloqueado:
        try:
            enviar_place_order(data, request_meta)
        except Exception as e:
            print(f"⚠️ Error con TikTok: {e}")

        try:
            enviar_purchase_meta(data, request_meta)
        except Exception as e:
            print(f"⚠️ Error con Meta CAPI: {e}")

        try:
            enviar_correo_pedido(data, pedido_id)
        except Exception as e:
            print(f"⚠️ Error con correo: {e}")
    else:
        print(f"🚫 Pedido {pedido_id} bloqueado por blacklist, no se envían píxeles ni correo")

    return {"ok": True, "id": pedido_id, "bloqueado": bloqueado}

@router.get("/buscar")
def buscar_pedidos(
    q: str = Query(..., min_length=2, max_length=60),
    limit: int = Query(10, ge=1, le=30),
    cursor: Optional[str] = None,
    user=Depends(verificar_admin),
):
    q = q.strip()
    if not q:
        return {"items": [], "next_cursor": None, "has_more": False}

    base_query = db.collection("pedidos")

    solo_digitos = re.sub(r"\D", "", q)
    es_telefono = len(solo_digitos) >= 4 and len(solo_digitos) >= len(q) - 3

    if es_telefono:
        valor = solo_digitos
        if valor.startswith("593"):
            valor = valor[3:]
        valor = valor.lstrip("0")
        if len(valor) < 4:
            return {"items": [], "next_cursor": None, "has_more": False}
    else:
        palabras = normalizar_texto(q).split()
        if not palabras or len(palabras[0]) < 2:
            return {"items": [], "next_cursor": None, "has_more": False}
        valor = palabras[0]

    query = base_query.where("busqueda", "array_contains", valor)

    if cursor:
        cursor_doc = base_query.document(cursor).get()
        if not cursor_doc.exists:
            return {"items": [], "next_cursor": None, "has_more": False}
        query = query.start_after(cursor_doc)

    docs = list(query.limit(limit + 1).stream())
    has_more = len(docs) > limit
    docs = docs[:limit]

    items = [{"id": d.id, **d.to_dict()} for d in docs]
    next_cursor = items[-1]["id"] if (has_more and items) else None

    return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

@router.get("/")
def listar_pedidos(
    limit: int = Query(10, ge=1, le=50),
    cursor: Optional[str] = None,
    user=Depends(verificar_admin),
):
    query = db.collection("pedidos").order_by("creadoEn", direction="DESCENDING")

    if cursor:
        query = query.start_after({"creadoEn": cursor})

    docs = list(query.limit(limit + 1).stream())
    has_more = len(docs) > limit
    docs = docs[:limit]

    items = [{"id": d.id, **d.to_dict()} for d in docs]
    next_cursor = items[-1].get("creadoEn") if (has_more and items) else None

    total = None
    if not cursor:
        try:
            total = db.collection("pedidos").count().get()[0][0].value
        except Exception as e:
            print(f"⚠️ No se pudo contar pedidos: {e}")

    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more,
        "total": total,
    }

@router.patch("/{pedido_id}/estado")
def cambiar_estado(
    pedido_id: str,
    estado: str,
    user=Depends(verificar_admin)
):
    if estado not in ESTADOS_VALIDOS:
        raise HTTPException(400, "Estado inválido")
    if estado == "guia_enviada":
        raise HTTPException(400, "Debes registrar la guía para despachar.")

    referencia = db.collection("pedidos").document(pedido_id)
    ahora = datetime.now(timezone.utc).isoformat()

    if estado == "aceptado":
        @firestore.transactional
        def aceptar(transaction):
            snap = referencia.get(transaction=transaction)
            if not snap.exists:
                raise HTTPException(404, "Pedido no encontrado")

            pedido = snap.to_dict() or {}
            anterior = pedido.get("estado")
            control = pedido.get("whatsappAceptado")

            if anterior == "aceptado":
                return {"ok": True, "yaAceptado": True, "whatsappAceptado": control}
            if anterior != "pendiente":
                raise HTTPException(409, "Solo puedes aceptar pedidos pendientes.")

            if not isinstance(control, dict):
                control = {"estado": "pendiente", "mensajeId": None, "confirmadoEn": None, "ultimoError": None}

            transaction.update(referencia, {
                "estado": "aceptado",
                "actualizadoEn": ahora,
                "whatsappAceptado": control
            })
            return {"ok": True, "yaAceptado": False, "whatsappAceptado": control}

        return aceptar(db.transaction())

    try:
        referencia.update({"estado": estado, "actualizadoEn": ahora})
    except NotFound:
        raise HTTPException(404, "Pedido no encontrado")

    return {"ok": True}

@router.patch("/{pedido_id}/despacho")
def registrar_despacho(
    pedido_id: str,
    despacho: PedidoDespacho,
    user=Depends(verificar_admin),
):
    referencia = db.collection("pedidos").document(pedido_id)

    @firestore.transactional
    def guardar(transaction):
        snapshot = referencia.get(transaction=transaction)
        if not snapshot.exists:
            raise HTTPException(404, "Pedido no encontrado")

        pedido = snapshot.to_dict() or {}
        estado_actual = pedido.get("estado")

        if estado_actual == "guia_enviada":
            if pedido.get("transportadora") == despacho.transportadora and pedido.get("numeroGuia") == despacho.numeroGuia:
                return {"ok": True, "yaRegistrado": True, "estado": "guia_enviada", "transportadora": despacho.transportadora, "numeroGuia": despacho.numeroGuia, "whatsappGuia": pedido.get("whatsappGuia")}
            if pedido.get("numeroGuia"):
                raise HTTPException(409, "El pedido ya tiene una guía diferente.")
        elif estado_actual != "aceptado":
            raise HTTPException(409, "Solo puedes despachar pedidos aceptados.")

        telefono = pedido.get("telefono", "").strip()
        if not telefono:
            raise HTTPException(400, "El pedido no tiene teléfono registrado.")

        ahora = (datetime.utcnow() - timedelta(hours=5)).isoformat()
        whatsapp_guia = {"estado": "pendiente", "mensajeId": None, "confirmadoEn": None, "ultimoError": None}

        transaction.update(referencia, {
            "estado": "guia_enviada",
            "transportadora": despacho.transportadora,
            "numeroGuia": despacho.numeroGuia,
            "guiaRegistradaEn": ahora,
            "actualizadoEn": ahora,
            "whatsappGuia": whatsapp_guia,
        })

        return {"ok": True, "yaRegistrado": False, "estado": "guia_enviada", "transportadora": despacho.transportadora, "numeroGuia": despacho.numeroGuia, "whatsappGuia": whatsapp_guia}

    return guardar(db.transaction())

class TicketWhatsApp(BaseModel):
    ticket: str = Field(min_length=40, max_length=300)

class ResultadoWhatsApp(TicketWhatsApp):
    accion: Literal["clic_ejecutado", "requiere_revision"]
    detalle: str = Field(default="", max_length=300)

def _telefono_ecuador(valor):
    digitos = re.sub(r"\D", "", str(valor or ""))
    if re.fullmatch(r"09\d{8}", digitos):
        return "593" + digitos[1:]
    if re.fullmatch(r"9\d{8}", digitos):
        return "593" + digitos
    if re.fullmatch(r"5939\d{8}", digitos):
        return digitos
    raise HTTPException(422, "El pedido no tiene un teléfono móvil ecuatoriano válido.")

def _mensaje_guia(transportadora, guia, pedido=None):
    datos = dict(pedido or {})
    datos["transportadora"] = transportadora
    datos["numeroGuia"] = guia
    plantilla = cargar_plantillas(db)["guia_enviada"]
    return renderizar_plantilla(plantilla, datos)

def _separar_ticket(ticket):
    pedido_id, separador, secreto = ticket.partition(".")
    if not separador or not re.fullmatch(r"[A-Za-z0-9_-]{6,150}", pedido_id) or not re.fullmatch(r"[A-Za-z0-9_-]{32,100}", secreto):
        raise HTTPException(400, "Autorización inválida.")
    digest = hashlib.sha256(secreto.encode()).hexdigest()
    ref = db.collection("pedidos").document(pedido_id)
    return ref, digest

def _control_por_ticket(pedido, digest, estado_requerido):
    for campo in ("whatsappAceptado", "whatsappGuia"):
        control = pedido.get(campo) or {}
        if control.get("estado") == estado_requerido and secrets.compare_digest(control.get("tokenHash") or "", digest):
            return campo, control
    raise HTTPException(409, "Autorización usada o inválida.")

@router.post("/{pedido_id}/whatsapp/autorizar", dependencies=[Depends(verificar_admin)])
def autorizar_whatsapp_guia(
    pedido_id: str,
    tipo: Literal["aceptado", "guia_enviada"] = "guia_enviada"
):
    ref = db.collection("pedidos").document(pedido_id)
    secreto = secrets.token_urlsafe(32)
    digest = hashlib.sha256(secreto.encode()).hexdigest()
    ahora = datetime.now(timezone.utc)
    vence = ahora + timedelta(minutes=5)

    @firestore.transactional
    def reservar(transaction):
        snap = ref.get(transaction=transaction)
        if not snap.exists:
            raise HTTPException(404, "Pedido no encontrado.")
        
        pedido = snap.to_dict() or {}
        configuracion = leer_configuracion_notificaciones(transaction=transaction)

        # CORRECCIÓN DE INDENTACIÓN AQUÍ
        if not notificacion_permitida(configuracion, tipo):
            raise HTTPException(409, "Esta notificación está desactivada en Lunio Store.")

        campo = "whatsappAceptado" if tipo == "aceptado" else "whatsappGuia"
        control = pedido.get(campo) or {}

        if pedido.get("estado") != tipo:
            raise HTTPException(409, "El pedido no está en el estado requerido.")
        if control.get("estado") != "pendiente":
            raise HTTPException(409, "Esta notificación ya fue reservada o intentada.")

        telefono = _telefono_ecuador(pedido.get("telefonoNormalizado") or pedido.get("telefono"))
        if tipo == "guia_enviada" and (not pedido.get("transportadora") or not pedido.get("numeroGuia")):
            raise HTTPException(422, "Faltan los datos del despacho.")

        modo_general = os.getenv("LUNIO_WHATSAPP_AUTO_ALLOW_ALL", "false").lower() == "true"
        telefono_prueba = os.getenv("LUNIO_WHATSAPP_AUTO_TEST_PHONE", "").strip()
        
        print("[LUNIO] Diagnóstico de autorización:", {
            "modo_general": modo_general,
            "numero_configurado": bool(telefono_prueba),
            "coincide": telefono == telefono_prueba,
            "telefono_pedido_ultimos4": telefono[-4:],
            "telefono_prueba_ultimos4": telefono_prueba[-4:],
        }, flush=True)
        
        if not modo_general and telefono != telefono_prueba:
            raise HTTPException(403, "Modo de prueba activo: este teléfono no está autorizado.")

        transaction.update(ref, {
            f"{campo}.estado": "reservado",
            f"{campo}.tokenHash": digest,
            f"{campo}.venceEn": vence,
            f"{campo}.ultimoError": None
        })

    reservar(db.transaction())
    return {"ticket": f"{pedido_id}.{secreto}", "venceEn": vence.isoformat()}

@router.post("/whatsapp/consumir")
def consumir_whatsapp_guia(datos: TicketWhatsApp):
    ref, digest = _separar_ticket(datos.ticket)
    ahora = datetime.now(timezone.utc)

    @firestore.transactional
    def consumir(transaction):
        snap = ref.get(transaction=transaction)
        if not snap.exists:
            raise HTTPException(404, "Pedido no encontrado.")

        pedido = snap.to_dict() or {}
        campo, control = _control_por_ticket(pedido, digest, "reservado")
        estado_requerido = "aceptado" if campo == "whatsappAceptado" else "guia_enviada"
        configuracion = leer_configuracion_notificaciones(transaction=transaction)

        if not notificacion_permitida(configuracion, estado_requerido):
            raise HTTPException(409, "El envío de WhatsApp fue desactivado.")
        if not control.get("venceEn") or control["venceEn"] <= ahora or pedido.get("estado") != estado_requerido:
            raise HTTPException(409, "Autorización vencida o pedido inválido.")

        telefono = _telefono_ecuador(pedido.get("telefonoNormalizado") or pedido.get("telefono"))

        if campo == "whatsappAceptado":
            plantilla = cargar_plantillas(db)["aceptado"]
            mensaje = renderizar_plantilla(plantilla, pedido)
        else:
            mensaje = _mensaje_guia(pedido["transportadora"], pedido["numeroGuia"], pedido)

        transaction.update(ref, {f"{campo}.estado": "intentando", f"{campo}.intentadoEn": ahora})
        return {"telefono": telefono, "mensaje": mensaje}

    return consumir(db.transaction())

@router.post("/whatsapp/resultado")
def registrar_resultado_whatsapp(datos: ResultadoWhatsApp):
    ref, digest = _separar_ticket(datos.ticket)
    ahora = datetime.now(timezone.utc)

    @firestore.transactional
    def registrar(transaction):
        snap = ref.get(transaction=transaction)
        if not snap.exists:
            raise HTTPException(404, "Pedido no encontrado.")

        pedido = snap.to_dict() or {}
        campo, _control = _control_por_ticket(pedido, digest, "intentando")

        transaction.update(ref, {
            f"{campo}.estado": datos.accion,
            f"{campo}.confirmadoEn": None,
            f"{campo}.ultimoError": datos.detalle if datos.accion == "requiere_revision" else None,
            f"{campo}.resultadoRegistradoEn": ahora,
            f"{campo}.tokenHash": firestore.DELETE_FIELD,
            f"{campo}.venceEn": firestore.DELETE_FIELD
        })

    registrar(db.transaction())
    return {"ok": True, "estado": datos.accion}

class ConfiguracionMensajesWhatsApp(BaseModel):
    aceptado: str = Field(min_length=10, max_length=2500)
    guia_enviada: str = Field(min_length=10, max_length=2500)

@router.get("/configuracion/mensajes", dependencies=[Depends(verificar_admin)])
def obtener_configuracion_mensajes():
    return {"plantillas": cargar_plantillas(db), "predeterminadas": PLANTILLAS_POR_DEFECTO}

@router.put("/configuracion/mensajes", dependencies=[Depends(verificar_admin)])
def guardar_configuracion_mensajes(datos: ConfiguracionMensajesWhatsApp):
    try:
        aceptado = validar_plantilla(datos.aceptado)
        guia = validar_plantilla(datos.guia_enviada)
    except ValueError as error:
        raise HTTPException(422, str(error))

    db.collection("configuracion").document("whatsapp").set({
        "aceptado": aceptado,
        "guia_enviada": guia,
        "actualizadoEn": datetime.now(timezone.utc)
    }, merge=True)

    return {"ok": True, "plantillas": {"aceptado": aceptado, "guia_enviada": guia}}

@router.get("/configuracion/notificaciones", dependencies=[Depends(verificar_admin)])
def obtener_configuracion_notificaciones():
    return leer_configuracion_notificaciones()

@router.put("/configuracion/notificaciones", dependencies=[Depends(verificar_admin)])
def actualizar_configuracion_notificaciones(datos: ConfiguracionNotificaciones):
    configuracion = datos.model_dump()
    db.collection("configuracion").document("whatsapp").set(
        {**configuracion, "actualizadoEn": datetime.now(timezone.utc)},
        merge=True
    )
    return {"ok": True, "configuracion": configuracion}
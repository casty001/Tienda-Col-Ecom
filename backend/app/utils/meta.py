import requests
import time
import hashlib
import unicodedata
from app.config import META_PIXELS, pixel_valido

def hash_sha256(valor):
    if not valor:
        return None
    return hashlib.sha256(str(valor).strip().lower().encode()).hexdigest()

def quitar_acentos(texto):
    return ''.join(
        c for c in unicodedata.normalize('NFD', texto)
        if unicodedata.category(c) != 'Mn'
    )

def enviar_purchase_meta(pedido: dict, request_meta: dict = None):
    # 1. Validamos a qué píxel va (A o B) usando la función de config.py
    pixel_key = pixel_valido(pedido.get("metaPixelId"))
    config = META_PIXELS[pixel_key]
    
    url = f"https://graph.facebook.com/v23.0/{config['pixel_id']}/events"

    telefono = str(pedido.get("telefono", ""))
    telefono = ''.join(filter(str.isdigit, telefono)).lstrip("0")
    
    # 👇 CORRECCIÓN COLOMBIA: Validamos que tenga el prefijo 57 (Colombia)
    if not telefono.startswith("57"):
        telefono = f"57{telefono}"

    nombre_completo = str(pedido.get("nombre", "")).strip()
    partes_nombre = nombre_completo.split(" ")
    primer_nombre = partes_nombre[0] if partes_nombre else ""
    apellido = " ".join(partes_nombre[1:]) if len(partes_nombre) > 1 else ""

    ciudad_raw = str(pedido.get("ciudad", "")).strip().lower().replace(" ", "")
    ciudad = quitar_acentos(ciudad_raw)

    departamento_raw = str(pedido.get("departamento", "")).strip().lower().replace(" ", "")
    departamento = quitar_acentos(departamento_raw)

    user_data = {
        "ph": [hash_sha256(telefono)],
        "external_id": [hash_sha256(telefono)],
    }

    if primer_nombre:
        user_data["fn"] = [hash_sha256(quitar_acentos(primer_nombre))]
    if apellido:
        user_data["ln"] = [hash_sha256(quitar_acentos(apellido))]
    if ciudad:
        user_data["ct"] = [hash_sha256(ciudad)]
    if departamento:
        user_data["st"] = [hash_sha256(departamento)]

    # 👇 CORRECCIÓN COLOMBIA: Cambiamos "ec" por "co"
    user_data["country"] = [hash_sha256("co")]

    if pedido.get("fbp"):
        user_data["fbp"] = pedido.get("fbp")
    if pedido.get("fbc"):
        user_data["fbc"] = pedido.get("fbc")
    if request_meta and request_meta.get("ip"):
        user_data["client_ip_address"] = request_meta.get("ip")
    if request_meta and request_meta.get("user_agent"):
        user_data["client_user_agent"] = request_meta.get("user_agent")

    payload = {
        "data": [
            {
                "event_name": "Purchase",
                "event_time": int(time.time()),
                "event_id": pedido.get("event_id"),
                "action_source": "website",
                "event_source_url": pedido.get("url", ""),
                "user_data": user_data,
                "custom_data": {
                    # 👇 CORRECCIÓN: Si vendes en pesos, cambia "USD" por "COP"
                    "currency": "COP", 
                    "value": float(pedido.get("precio") or 0),
                    "content_ids": [pedido.get("productoId")],
                    "content_name": pedido.get("productoNombre"),
                    "content_type": "product",
                }
            }
        ]
    }

    # 2. Inyectamos el test_event_code si está configurado (solo para pruebas)
    if config["test_event_code"]:
        payload["test_event_code"] = config["test_event_code"]

    # 3. Enviamos usando el token del píxel correcto
    response = requests.post(
        url,
        json=payload,
        params={"access_token": config["access_token"]},
        timeout=10
    )

    # 4. Este es el log que dirá [A] o [B]
    print(f"✅ META [{pixel_key}] Purchase {response.status_code}: {response.text}")
    print(f"🔍 PAYLOAD ENVIADO A META [{pixel_key}]:", payload)
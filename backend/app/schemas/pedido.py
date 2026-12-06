from pydantic import BaseModel, Field, field_validator
from typing import Optional
import re

class PedidoCreate(BaseModel):
    nombre: str
    telefono: str
    departamento: Optional[str] = ""
    ciudad: str
    direccion: str
    referencia: Optional[str] = ""
    productoId: str
    productoNombre: str
    precio: float
    precioBase: Optional[float] = None          
    costoEnvio: Optional[float] = 0              
    envioPrioritario: Optional[bool] = False     
    opcionIndex: Optional[int] = Field(default=None, ge=0, le=10)  
    opcionSeleccionadaTitulo: Optional[str] = "" 
    imagen: Optional[str] = ""
    event_id: Optional[str] = None
    fbp: Optional[str] = None
    fbc: Optional[str] = None
    ttclid: Optional[str] = None
    anonId: Optional[str] = None
    url: Optional[str] = None
    metaPixelId: Optional[str] = None  # 👈 ESTA ES LA LÍNEA NUEVA


    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, v: str) -> str:
        # Limpiamos cualquier espacio, guion o paréntesis
        limpio = "".join(filter(str.isdigit, v))
        
        # En Colombia, los celulares tienen 10 dígitos y empiezan por 3
        if len(limpio) != 10 or not limpio.startswith("3"):
            raise ValueError(
                "Digita correctamente tu número de celular colombiano (10 dígitos, ej: 3123456789)"
            )
            
        return limpio

class PedidoDespacho(BaseModel):
    transportadora: str = Field(min_length=2, max_length=60)
    numeroGuia: str = Field(min_length=4, max_length=80)

    @field_validator("transportadora", "numeroGuia")
    @classmethod
    def limpiar_dato_logistico(cls, valor: str) -> str:
        valor = valor.strip()

        if not valor:
            raise ValueError("El campo no puede estar vacío")

        return valor

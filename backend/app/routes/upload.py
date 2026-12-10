import cloudinary
import cloudinary.uploader

from fastapi import (
    APIRouter,
    UploadFile,
    File,
    Depends
)

from app.dependencies.auth import (
    verificar_admin
)

from app.config import (
    CLOUDINARY_CLOUD_NAME,
    CLOUDINARY_API_KEY,
    CLOUDINARY_API_SECRET
)

router = APIRouter()

cloudinary.config(
    cloud_name=CLOUDINARY_CLOUD_NAME,
    api_key=CLOUDINARY_API_KEY,
    api_secret=CLOUDINARY_API_SECRET,
    secure=True
)

@router.post("/imagen")
async def subir_imagen(
    file: UploadFile = File(...),
    user=Depends(verificar_admin)
):

    result = (
        cloudinary.uploader.upload(
            file.file,
            folder="tienda_drop/productos"
        )
    )

    return {
        "ok": True,
        "url": result["secure_url"],
        "public_id": result["public_id"]
    }
@router.post("/video")
async def subir_video(
    file: UploadFile = File(...),
    user=Depends(verificar_admin)
):
    # Validar que sea video
    if not file.content_type.startswith("video/"):
        return {"ok": False, "error": "El archivo debe ser un video"}

    try:
        # Subir a Cloudinary con optimización automática
        result = cloudinary.uploader.upload(
            file.file,
            resource_type="video", # 👈 Clave para videos
            folder="tienda_drop/videos",
            eager=[
                # Cloudinary comprime y genera una versión mp4 optimizada
                {"quality": "auto", "fetch_format": "mp4", "width": 800, "crop": "limit"}
            ],
            eager_async=False # Esperar a que se procese la transformación
        )

        return {
            "ok": True,
            "url": result["secure_url"],
            "public_id": result["public_id"]
        }
    except Exception as e:
        print(f"Error subiendo video: {e}")
        return {"ok": False, "error": str(e)}
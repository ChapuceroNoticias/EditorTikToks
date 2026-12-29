# Editor de TikToks

Arma TikToks 9:16 a partir de un video base, imágenes, videos y un guion con marcas. Corre en Windows, en la propia PC.

## Instalar en otra PC
1. Botón verde **Code** > **Download ZIP** y descomprime en una carpeta fija (por ejemplo `C:\EditorTikToks`).
2. Abre `revisar.bat`: busca lo que esa PC ya tiene.
3. Si lo pide, abre `instalar.bat` (si falta un Python compatible, instala Python 3.12 sin tocar el que ya tengas).
4. Abre `iniciar.bat`.
5. Opcional: `acceso_directo.bat` crea el icono en el escritorio.

## Actualizaciones
`iniciar.bat` revisa si hay versión nueva y la instala sola. No toca los proyectos ni los ajustes de cada PC.

## Publicar una versión
`publicar.bat` sube los cambios de esta PC. La primera vez pide entrar a GitHub.

## Modelos incluidos
YuNet (rostros), U2Net-p (objeto principal), Robust Video Matting (recorte, GPL-3.0) y PP-OCR (letreros).

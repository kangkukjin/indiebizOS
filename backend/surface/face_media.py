"""공개 표면 공통 사진 처리. 가족신문의 비공개 원본 보관에는 매직 검사만 쓴다."""
import io

IMG_MAX_BYTES = 20 * 1024 * 1024
IMG_MAX_DIM = 1600


def looks_image(head: bytes, *, allow_heif=False) -> bool:
    return (head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a"))
            or (head.startswith(b"RIFF") and head[8:12] == b"WEBP")
            or (allow_heif and head[4:8] == b"ftyp" and head[8:12] in
                (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis")))


def jpeg(data: bytes, *, allow_heif=False) -> bytes:
    from PIL import Image, ImageOps
    if len(data) > IMG_MAX_BYTES or not looks_image(data[:16], allow_heif=allow_heif):
        raise ValueError("지원하는 이미지가 아닙니다.")
    try:
        with Image.open(io.BytesIO(data)) as original:
            if original.width * original.height > 50_000_000:
                raise ValueError("해상도가 너무 큽니다.")
            original.thumbnail((IMG_MAX_DIM, IMG_MAX_DIM))
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.info.clear()
            out = io.BytesIO()
            image.save(out, "JPEG", quality=85)
            return out.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        raise ValueError("사진을 읽을 수 없습니다.") from e


async def read_limited(request, limit=IMG_MAX_BYTES):
    from fastapi import HTTPException
    length = request.headers.get("content-length")
    if length and (not length.isdecimal() or int(length) > limit):
        raise HTTPException(413, "too large")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "too large")
        data.extend(chunk)
    return bytes(data)

"""Secure image handling: validation, EXIF-aware orientation, resizing and compression."""
import io
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "MPO"}
MAX_PIXELS = 40_000_000  # decompression-bomb guard
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class ImageRejected(ValueError):
    pass


def safe_stem(name: str) -> str:
    stem = Path(name).stem
    return "".join(c for c in stem if c.isalnum() or c in "-_")[:60] or "photo"


def process_image(data: bytes, *, max_size=640, square=True, quality=84, fmt="JPEG") -> bytes:
    """Validate raw bytes and return a re-encoded, resized image (metadata stripped)."""
    limit = settings.MAX_PHOTO_UPLOAD_MB * 1024 * 1024
    if len(data) > limit:
        raise ImageRejected(f"Image larger than {settings.MAX_PHOTO_UPLOAD_MB} MB.")
    try:
        probe = Image.open(io.BytesIO(data))
        probe.verify()  # structural check
        img = Image.open(io.BytesIO(data))
        if img.format not in ALLOWED_FORMATS:
            raise ImageRejected(f"Unsupported image format {img.format}.")
        if img.width * img.height > MAX_PIXELS:
            raise ImageRejected("Image dimensions are too large.")
        img = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ImageRejected(f"Not a valid image ({exc.__class__.__name__}).")

    has_alpha = img.mode in ("RGBA", "LA", "P") and fmt == "PNG"
    img = img.convert("RGBA" if has_alpha else "RGB")
    if square:
        img = ImageOps.fit(img, (max_size, max_size), Image.Resampling.LANCZOS, centering=(0.5, 0.35))
    else:
        img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    if fmt == "PNG":
        img.save(out, "PNG", optimize=True)
    else:
        img.save(out, "JPEG", quality=quality, optimize=True, progressive=True)
    return out.getvalue()


def save_photo(field, data: bytes, base_name: str, **kwargs):
    """Process and store into an ImageField (does not save the model)."""
    processed = process_image(data, **kwargs)
    ext = ".png" if kwargs.get("fmt") == "PNG" else ".jpg"
    if field:
        try:
            field.delete(save=False)
        except Exception:
            pass
    field.save(f"{safe_stem(base_name)}{ext}", ContentFile(processed), save=False)


def save_uploaded(field, upload, base_name=None, **kwargs):
    if upload.size > settings.MAX_PHOTO_UPLOAD_MB * 1024 * 1024:
        raise ImageRejected(f"Image larger than {settings.MAX_PHOTO_UPLOAD_MB} MB.")
    if Path(upload.name).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise ImageRejected("Allowed formats: JPG, PNG, WEBP, GIF, BMP.")
    save_photo(field, upload.read(), base_name or upload.name, **kwargs)


# ------------------------------------------------------------------ generated artwork (demo / defaults)
def _font(size, bold=True):
    candidates = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                  "C:/Windows/Fonts/arialbd.ttf", "/Library/Fonts/Arial Bold.ttf"]
    for c in candidates:
        try:
            return ImageFont.truetype(c, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _hex(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def generate_avatar(initials: str, color: str, size=480) -> bytes:
    base = _hex(color)
    img = Image.new("RGB", (size, size), base)
    draw = ImageDraw.Draw(img)
    for i in range(size):  # diagonal gradient
        shade = tuple(max(0, int(c * (0.55 + 0.45 * (1 - i / size)))) for c in base)
        draw.line([(0, i), (size, i)], fill=shade)
    draw.ellipse([size * 0.18, size * 0.62, size * 0.82, size * 1.25], fill=tuple(min(255, c + 40) for c in base))
    draw.ellipse([size * 0.32, size * 0.18, size * 0.68, size * 0.56], fill=tuple(min(255, c + 60) for c in base))
    font = _font(int(size * 0.2))
    draw.text((size / 2, size * 0.37), initials[:2], font=font, fill=(255, 255, 255), anchor="mm")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def generate_logo(short: str, color: str, size=400) -> bytes:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    c = _hex(color)
    shield = [(size * 0.5, size * 0.04), (size * 0.92, size * 0.18), (size * 0.86, size * 0.62),
              (size * 0.5, size * 0.96), (size * 0.14, size * 0.62), (size * 0.08, size * 0.18)]
    draw.polygon(shield, fill=c + (255,))
    inner = [(x * 0.84 + size * 0.08, y * 0.84 + size * 0.07) for x, y in shield]
    draw.polygon(inner, fill=tuple(min(255, v + 35) for v in c) + (255,), outline=(255, 255, 255, 230), width=6)
    draw.text((size / 2, size * 0.47), short[:3].upper(), font=_font(int(size * 0.24)), fill=(255, 255, 255, 255),
              anchor="mm")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()

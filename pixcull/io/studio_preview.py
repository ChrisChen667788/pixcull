"""Bounded Canon CR3 embedded preview for Studio thumbnails and analysis only."""

import io

from PIL import Image, ImageOps


def _box(data, kind):
    i = data.index(kind)
    if i < 4:
        raise ValueError
    length = int.from_bytes(data[i - 4 : i], "big")
    if length < 8 or i - 4 + length > len(data):
        raise ValueError
    return data[i + 4 : i - 4 + length]


def _canon(path, side):
    # PRVW is typically near the beginning, before the much larger raw mdat.
    with path.open("rb") as f:
        data = f.read(256 * 1024)
        if data[4:12] != b"ftypcrx ":
            raise ValueError
        i = data.index(b"PRVW")
        size = int.from_bytes(data[i - 4 : i], "big")
        if not 24 < size <= 4 * 1024**2:
            raise ValueError
        if i - 4 + size > len(data):
            data += f.read(i - 4 + size - len(data))
    preview = _box(data, b"PRVW")
    length = int.from_bytes(preview[12:16], "big")
    jpeg = preview[16 : 16 + length]
    if len(jpeg) != length or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
        raise ValueError
    with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
        if (
            max(image.size) < side
            or max(image.size) > 8192
            or image.width * image.height > 24_000_000
        ):
            raise ValueError
        primary = Image.Exif()
        primary.load(_box(data, b"CMT1"))
        # Preview JPEGs often have no orientation of their own.
        image.getexif()[274] = primary.get(274, image.getexif().get(274, 1))
        if side <= 420:
            image.draft("RGB", (side, side))
        photo = ImageOps.exif_transpose(image).convert("RGB")
        photo.thumbnail((side, side), Image.Resampling.LANCZOS)
        extra = Image.Exif()
        if b"CMT2" in data[:i]:
            extra.load(_box(data, b"CMT2"))
        # Some bodies store capture tags in CMT1 only. A JPEG embedded by
        # an editor can have an unrelated creation date and camera serial.
        tags = photo.getexif()
        if 34665 in tags:
            del tags[34665]
        for key in (
            272,
            306,
            42033,
            50735,
            36867,
            37520,
            37521,
            36880,
            36881,
            37380,
            37382,
            37386,
            33434,
            33437,
            34855,
        ):
            value = extra.get(key, primary.get(key))
            if value is not None:
                tags[key] = value
            elif key in tags:
                del tags[key]
        photo.info["pixcull_preview"] = "embedded"
        return photo


def load_preview(path, max_side, *, raise_io=False):
    if path.suffix.lower() == ".cr3":
        try:
            return _canon(path, max_side)
        except Exception as exc:
            if raise_io and isinstance(exc, OSError) and exc.errno is not None:
                raise
            # Absent, malformed or unsupported camera layout. Use LibRaw.
            pass
    from pixcull.io.loader import load_image

    return load_image(path, max_side=max_side, raise_io=raise_io)


def gallery_preview(path, side):
    """Reduce JPEGs inside the decoder. Only used by the gallery, never by scoring."""
    if path.suffix.lower() not in (".jpg", ".jpeg"):
        return load_preview(path, side)
    try:
        with Image.open(path, formats=["JPEG"]) as original:
            if original.mode not in ("RGB", "L"):
                return load_preview(path, side)
            # Ask libjpeg to keep at least the requested *long* edge before
            # orientation. Square requests overdecode panoramas and portraits.
            scale = min(1.0, side / max(original.size))
            target = tuple(max(1, round(n * scale)) for n in original.size)
            original.draft(original.mode, target)
            result = ImageOps.exif_transpose(original).convert("RGB")
            result.thumbnail((side, side), Image.Resampling.LANCZOS)
            return result
    except (ValueError, OSError, SyntaxError):
        return load_preview(path, side)

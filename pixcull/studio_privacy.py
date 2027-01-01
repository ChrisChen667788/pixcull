"""Metadata classes by default. Local values only on an explicit single-photo request."""

from __future__ import annotations

from PIL import Image, ImageOps

from pixcull.io.formats import RAW_EXTS

LOCATION_TAGS = {
    34853: "gps",
    270: "description",
    40092: "comment",
    700: "xmp",
    33723: "iptc",
    34377: "photoshop",
}


def inspect(image):
    hints = set()
    tags = image.getexif()
    for tag, name in LOCATION_TAGS.items():
        if tag in tags:
            hints.add(name)
    if image.info.get("exif") and tags.get_ifd(-1):
        hints.add("thumbnail")
    if 34665 in tags and 37510 in tags.get_ifd(34665):
        hints.add("comment")
    if any(image.info.get(k) for k in ("xmp", "XML:com.adobe.xmp")):
        hints.add("xmp")
    if image.info.get("photoshop"):
        hints.add("photoshop")
    if image.info.get("comment"):
        hints.add("comment")
    if image.format == "PNG" and getattr(image, "text", {}):
        hints.add("text")
    for marker, value in getattr(image, "applist", []):
        if marker == "APP13":
            hints.add("iptc")
        if marker == "APP1" and not value.startswith(b"Exif\0\0"):
            hints.add("xmp")
        if marker == "COM":
            hints.add("comment")
        if marker == "APP0" and value.startswith(b"JFIF\0") and any(value[12:14]):
            hints.add("thumbnail")
        if marker == "APP0" and value.startswith(b"JFXX\0"):
            hints.add("thumbnail")
    return sorted(hints)


def preflight(indices, source):
    if len(indices) > 120:
        raise ValueError("每次最多检查 120 张，请分批复核")
    rows = []
    for i in indices:
        try:
            path = source(i)
            if path.suffix.lower() in RAW_EXTS:
                rows.append({"i": i, "unknown": True, "reason": "raw", "hints": []})
                continue
            with Image.open(path) as im:
                hints = inspect(im)
            source(i)
            rows.append({"i": i, "unknown": False, "hints": hints})
        except (ValueError, OSError, SyntaxError, TypeError, KeyError, IndexError, Image.DecompressionBombError):
            rows.append({"i": i, "unknown": True, "reason": "unreadable", "hints": []})
    return {"rows": rows}


def verify_stripped(im):
    if inspect(im) or (im.format in ("JPEG", "PNG") and im.info.get("exif")):
        raise ValueError("成品仍有定位或描述性元数据，请检查输出设置")


def _coordinates(gps):
    def read(tag, positive, negative, maximum):
        sign = gps[tag]
        if sign not in (positive, negative):
            raise ValueError
        d, m, s = map(float, gps[tag + 1])
        result = d + m / 60 + s / 3600
        if not (0 <= d <= maximum and 0 <= m < 60 and 0 <= s < 60 and result <= maximum):
            raise ValueError
        return round(result if sign == positive else -result, 6)

    try:
        return [read(1, "N", "S", 90), read(3, "E", "W", 180)]
    except (KeyError, ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None


def _embedded(image):
    """Bound reads to this EXIF packet. Re-encode pixels without thumbnail metadata."""
    import base64
    import io

    packet = image.info.get("exif", b"")
    if not packet.startswith(b"Exif\0\0"):
        return None
    directory = image.getexif().get_ifd(-1)
    start, length = directory.get(513), directory.get(514)
    if (
        type(start) is not int
        or type(length) is not int
        or start < 8
        or not 1 <= length <= 262144
        or start + length > len(packet) - 6
    ):
        return None
    with Image.open(
        io.BytesIO(packet[6 + start : 6 + start + length]), formats=["JPEG"]
    ) as embedded:
        if max(embedded.size) > 1024:
            return None
        embedded.thumbnail((160, 160))
        stream = io.BytesIO()
        pixels = ImageOps.exif_transpose(embedded).convert("RGB")
        pixels.info.clear()
        pixels.save(stream, "JPEG", quality=85)
        return base64.b64encode(stream.getvalue()).decode("ascii")


_XMP_NAMES = {
    "{http://ns.adobe.com/photoshop/1.0/}" + name for name in ("City", "State", "Country")
} | {
    "{http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/}Location",
    "{http://iptc.org/std/Iptc4xmpExt/2008-02-29/}Sublocation",
    "{http://iptc.org/std/Iptc4xmpExt/2008-02-29/}City",
    "{http://iptc.org/std/Iptc4xmpExt/2008-02-29/}ProvinceState",
    "{http://iptc.org/std/Iptc4xmpExt/2008-02-29/}CountryName",
}


def _xmp_places(image):
    """Only explicit, scalar location properties of one bounded local packet."""
    from xml.etree import ElementTree

    raw = image.info.get("xmp") or image.info.get("XML:com.adobe.xmp") or image.getexif().get(700)
    if not raw:
        return
    if not isinstance(raw, (str, bytes)) or len(raw) > 262144:
        return
    try:
        xml = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
        if "\x00" in xml or "<!" in xml or xml.count("<") > 4096:
            return
        root = ElementTree.fromstring(xml)
    except (UnicodeError, ValueError, ElementTree.ParseError):
        return
    for item in root.iter():
        for key, value in item.attrib.items():
            if key in _XMP_NAMES:
                yield value
        if item.tag in _XMP_NAMES and not len(item):
            yield item.text


def _places(image):
    # Only surface known description / location fields, never an entire metadata packet.
    from PIL import IptcImagePlugin

    fields = []

    def add(value):
        if isinstance(value, bytes):
            value = value.decode("utf8", errors="replace")
        if isinstance(value, str):
            text = " ".join(value.replace("\0", " ").split())[:160]
            if text and text not in fields and len(fields) < 8:
                fields.append(text)

    add(image.getexif().get(270))
    if image.format in ("JPEG", "TIFF"):
        iptc = IptcImagePlugin.getiptcinfo(image) or {}
        for tag in (92, 90, 95, 101):
            value = iptc.get((2, tag))
            if isinstance(value, list):
                for field in value[:8]:
                    add(field)
            else:
                add(value)
    for value in _xmp_places(image):
        add(value)
    if image.format == "PNG":
        for key in ("Location", "City", "Description"):
            add(image.text.get(key))
    return fields


def reveal(path):
    """Return one explicitly requested local preview. No persistence or external lookup."""
    if path.suffix.lower() in RAW_EXTS:
        raise ValueError("无法确认 RAW 内嵌信息，请在原厂工具中检查。")
    try:
        with Image.open(path) as image:
            tags = image.getexif()
            gps = _coordinates(tags.get_ifd(34853)) if 34853 in tags else None
            return {"coordinates": gps, "places": _places(image), "thumbnail": _embedded(image)}
    except (
        OSError,
        SyntaxError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        Image.DecompressionBombError,
    ) as exc:
        raise ValueError("部分信息无法安全读取，请检查原片。") from exc


def itinerary(indices, source):
    """Session-only coarse place buckets. Neither a coordinate nor a stable hash leaves this call."""
    from datetime import UTC, datetime, timedelta

    from pixcull.studio_field import describe

    sites = {}
    rows = []
    for i in indices:
        path = source(i)
        location = None
        if path.suffix.lower() not in RAW_EXTS:
            with Image.open(path) as image:
                tags = image.getexif()
                gps = _coordinates(tags.get_ifd(34853)) if 34853 in tags else None
                if gps is not None:
                    cell = tuple(round(value, 2) for value in gps)
                    location = sites.setdefault(cell, len(sites) + 1)
        local = describe(path)["local"]
        day = period = None
        if local is not None:
            clock = datetime.fromtimestamp(local, UTC)
            day = (clock - timedelta(hours=4)).date().isoformat()
            hour = clock.hour
            period = (
                "夜间"
                if hour < 4 or hour >= 20
                else "清晨"
                if hour < 9
                else "日间"
                if hour < 16
                else "傍晚"
            )
        rows.append({"i": i, "place": location, "day": day, "period": period})
    return {"stops": rows}

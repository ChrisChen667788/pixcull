"""XMP sidecar read/write for Lightroom / Capture One interop.

We write a minimal Adobe-flavored XMP packet with two fields:

* ``xmp:Rating`` — 0..5 stars, or an existing -1 reject. Lightroom and Capture One both read this.
* ``xmp:Label`` — color flag (``Green``/``Yellow``/``Red``/...). Optional;
  empty string means "don't set a label".

With darktable naming the full name is retained as <name.ext>.xmp.
By default the sidecar lives next to the image as ``<stem>.xmp``. Both editors look
for the sidecar by stem, so ``IMG_0042.JPG`` and ``IMG_0042.CR3`` share
the same ``IMG_0042.xmp`` — when both exist on disk, the editor that
opens the JPG and the editor that opens the RAW will both see the rating.

Why a hand-written XMP rather than ``python-xmp-toolkit``: the toolkit
needs the Exempi C library, which is a heavy dep for a one-tag write.
The format below is what Lightroom itself emits when you star an image
via Develop → Metadata → Save Metadata to File, minus the dozens of
tags Lightroom adds for its own bookkeeping. Tested in LR Classic 13.x
and Capture One 23.

Existing catalogue and darktable packets keep their develop history even
on explicit star overrides. Ambiguous layouts are refused. Changes are
committed by atomic replacement after checking the destination again.
"""

from __future__ import annotations

from pathlib import Path
import re
from xml.sax.saxutils import escape, unescape

# UUID required by the XMP spec to mark the start/end of a packet — must be
# this exact byte sequence for Adobe tools to recognize the file as XMP.
_XPACKET_UUID = "W5M0MpCehiHzreSzNTczkc9d"

# Adobe's color label vocabulary. Lightroom recognizes these strings; case
# matters. We export "" → no <xmp:Label> tag (LR shows "no label").
_VALID_LABELS = frozenset({"", "Red", "Yellow", "Green", "Blue", "Purple"})


#: v3.23 — keywords PixCull owns. Everything else in a sidecar belongs
#: to the photographer.
PIXCULL_KEYWORD_PREFIX = "PixCull:"


def sidecar_path(image_path: Path, naming: str = "lightroom") -> Path:
    path = Path(image_path)
    if naming == "darktable":
        return path.with_name(path.name + ".xmp")
    if naming != "lightroom":
        raise ValueError("naming must be lightroom or darktable")
    return path.with_suffix(".xmp")


def read_xmp_keywords(image_path: Path, naming: str = "lightroom") -> list[str]:
    """Keywords already in the sidecar, in file order.

    Returns [] when there is no sidecar or no `dc:subject` block. Used to
    make PixCull's write additive instead of destructive.
    """
    sidecar = sidecar_path(image_path, naming)
    if not sidecar.exists():
        return []
    try:
        text = sidecar.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    block = re.search(r"<dc:subject>(.*?)</dc:subject>", text, re.S)
    if not block:
        return []
    return [unescape(x.strip()) for x in
            re.findall(r"<rdf:li[^>]*>(.*?)</rdf:li>", block.group(1), re.S)
            if x.strip()]


def _override_xmp_fields(packet: str, root, rating: int, label: str) -> str:
    """Patch existing scalar fields only. Never reserialize third-party XML.

    Compare the patched tree with the expected edit before allowing a write.
    Unsupported or ambiguous representations must leave the sidecar intact.
    """
    import xml.etree.ElementTree as ET

    rdf = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
    descriptions = root.findall(f"./{rdf}Description" if root.tag == rdf + "RDF"
                                else f"./{rdf}RDF/{rdf}Description")
    for field, value in (("Rating", str(rating)), ("Label", label)):
        if not value:
            continue
        tag = "{http://ns.adobe.com/xap/1.0/}" + field
        holders = [d for d in descriptions if tag in d.attrib]
        elements = [e for d in descriptions for e in d.findall(tag)]
        if not holders and not elements:
            continue  # Missing fields are added by write_xmp.
        if len(holders) + len(elements) != 1:
            raise ValueError(f"Ambiguous XMP {field}")
        # Both inputs are validated above (integer or fixed colour name).
        if holders:
            holders[0].set(tag, value)
            pattern = rf"""(\sxmp:{field}\s*=\s*(["']))[^<]*?(\2)"""
        else:
            if len(elements[0]):
                raise ValueError(f"Unsupported XMP {field}")
            elements[0].text = value
            pattern = rf"(<xmp:{field}\s*>)([^<]*)(</xmp:{field}\s*>)"
        packet, count = re.subn(pattern, lambda m: m[1] + value + m[3], packet)
        if count != 1:
            raise ValueError(f"Unsupported XMP {field}")
    if ET.tostring(ET.fromstring(packet)) != ET.tostring(root):
        raise ValueError("Unsupported XMP metadata layout")
    return packet


def _merge_lightroom(packet, fresh, rating, label, preserve):
    """Patch the supported fields only. A new packet must never replace camera edits."""
    import xml.etree.ElementTree as ET

    rdf = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
    xmp = "{http://ns.adobe.com/xap/1.0/}"
    dc = "{http://purl.org/dc/elements/1.1/}"
    if "<!DOCTYPE" in packet:
        raise ValueError("Unsupported XMP document type")
    try:
        root = ET.fromstring(packet)
        generated = ET.fromstring(fresh).find(f"./{rdf}RDF/{rdf}Description")
    except ET.ParseError as exc:
        raise ValueError("Invalid catalogue sidecar") from exc
    containers = [root] if root.tag == rdf + "RDF" else root.findall(rdf + "RDF")
    if len(containers) != 1 or packet.count("</rdf:RDF>") != 1:
        raise ValueError("Expected a single RDF packet")
    container = containers[0]
    descriptions = container.findall(rdf + "Description")
    if not descriptions or any(d.get(rdf + "about", "") for d in descriptions):
        raise ValueError("Unsupported XMP resource")

    def existing(tag):
        fields = [e for d in descriptions for e in d.findall(tag)]
        attributes = [d.get(tag) for d in descriptions if tag in d.attrib]
        if len(fields) + len(attributes) > 1:
            raise ValueError("Ambiguous catalogue field")
        return fields, attributes

    # Explicit overrides may change ratings and labels, never the develop history.
    fields, attrs = existing(xmp + "Rating")
    prior = attrs[0] if attrs else (fields[0].text if fields else None)
    if not preserve or (prior is not None and prior.strip() in ("", "0")):
        packet = _override_xmp_fields(packet, root, rating, "" if preserve else label)

    # A new Description adds only missing properties. Preserve existing captions,
    # translations and headlines even when the export supplies generated copy.
    additions = []
    namespaces = {xmp: "xmp", dc: "dc", "{http://ns.adobe.com/photoshop/1.0/}": "photoshop"}
    for node in generated:
        ns, local = node.tag.split("}", 1)
        name = namespaces[ns + "}"] + ":" + local
        fields, attrs = existing(node.tag)
        if not fields and not attrs:
            start = fresh.index("<" + name + ">")
            end = fresh.index("</" + name + ">", start) + len(name) + 3
            additions.append(fresh[start:end])
            continue
        if node.tag != dc + "subject":
            continue

        # Only the conventional unqualified Bag is safe to replace. Refuse
        # alternate layouts instead of flattening hierarchical or localized data.
        if not fields or fields[0].attrib or len(fields[0]) != 1:
            raise ValueError("Unsupported XMP keywords")
        bag = fields[0][0]
        if (bag.tag != rdf + "Bag" or bag.attrib or (bag.text or "").strip()
                or any(li.tag != rdf + "li" or li.attrib or len(li)
                       or (li.tail or "").strip() for li in bag)):
            raise ValueError("Unsupported XMP keyword structure")
        keywords = [li.text or "" for li in bag
                    if preserve and not (li.text or "").strip().startswith(PIXCULL_KEYWORD_PREFIX)]
        for li in node[0]:
            if li.text and li.text not in keywords:
                keywords.append(li.text)
        bag[:] = []
        bag.text = None
        for word in keywords:
            ET.SubElement(bag, rdf + "li").text = word
        items = "".join(f"<rdf:li>{escape(k)}</rdf:li>" for k in keywords)
        pattern = r"(<dc:subject>\s*<rdf:Bag>)(.*?)(</rdf:Bag>\s*</dc:subject>)"
        packet, count = re.subn(pattern, lambda m: m[1] + items + m[3], packet, flags=re.S)
        if count != 1:
            raise ValueError("Unsupported catalogue keyword layout")

    if additions:
        wrapper = fresh[fresh.index("<rdf:Description "):fresh.index("<xmp:Rating>")]
        block = wrapper + "".join(additions) + "</rdf:Description>"
        container.append(ET.fromstring(block.replace(
            "<rdf:Description ", '<rdf:Description xmlns:rdf="' + rdf[1:-1] + '" ', 1)))
        packet = packet.replace("</rdf:RDF>", block + "</rdf:RDF>")
    try:
        verified = ET.fromstring(packet)
    except ET.ParseError as exc:
        raise ValueError("Invalid catalogue output") from exc
    if ET.tostring(verified) != ET.tostring(root):
        raise ValueError("Unexpected changes to catalogue metadata")
    return packet


def _sidecar_state(path):
    try:
        stat = path.lstat()
    except FileNotFoundError:
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular XMP file")
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns



def write_xmp(image_path: Path, rating: int, color_label: str = "",
                 keywords: list[str] | None = None,
                 description: str = "",
                 headline: str = "",
                 preserve_existing: bool = True, naming: str = "lightroom") -> Path:
    """Write Lightroom-compatible XMP sidecar next to ``image_path``.

    Args:
        image_path: source image (any extension); sidecar is ``<stem>.xmp``
            in the same directory. The image itself doesn't need to exist —
            we only use its path for naming the sidecar.
        rating: 0..5; clamped silently if outside range. 0 = "unrated".
        color_label: one of "", "Red", "Yellow", "Green", "Blue", "Purple".
            Anything else raises ValueError to catch typos at the call site.
        keywords: V29 — list of IPTC ``dc:subject`` keywords to embed.
            Photojournalism + commercial workflows search by these in
            Lr / C1 catalogs ("show me all PixCull:keep + scene:portrait").
            Empty list / None = no <dc:subject> block.
        description: V29 — IPTC ``dc:description`` (LR's "Caption" field).
            Free-form text; typically PixCull's per-image verdict.
            Empty = no caption block written.
        headline: V29 — IPTC ``photoshop:Headline`` (LR's "Headline").
            Short single-line; typically PixCull's top strength phrase.
            Empty = no headline block.

    Returns:
        Path to the written .xmp file.
    """
    # v3.23 — a rating the photographer set by hand is a judgement.
    # PixCull's is a proposal.
    #
    # Until now this function built a fresh sidecar and wrote it over
    # whatever was there, so a photographer who had already starred,
    # colour-labelled and keyworded a shoot in Lightroom lost all of it
    # the first time they pointed PixCull at the folder. Silently. That
    # is the worst thing in this whole block and nothing in the repo
    # asserted against it.
    #
    # Capture One's Assisted Review is the design being followed: its
    # tags are ADDITIVE, alongside the photographer's own stars. So
    # PixCull's verdict travels in the keywords — `PixCull:keep` and the
    # rest already exist — and an existing rating or label is left alone.
    #
    # `preserve_existing=False` restores the old behaviour for a caller
    # that genuinely wants PixCull's rating to win.
    sidecar = sidecar_path(image_path, naming)
    initial = _sidecar_state(sidecar)
    # Both writers preserve occupied scalar fields in the packet itself.
    # Read keyword text from the parsed RDF, never from a lossy regex copy.
    if color_label not in _VALID_LABELS:
        raise ValueError(
            f"color_label must be one of {sorted(_VALID_LABELS)}, "
            f"got {color_label!r}"
        )
    rating = max(0, min(5, int(rating)))

    label_tag = (
        f"      <xmp:Label>{escape(color_label)}</xmp:Label>\n"
        if color_label else ""
    )

    # V29 — IPTC namespace blocks. ``dc:`` is Dublin Core, the
    # standard XMP wrapper for keywords + descriptions. ``photoshop:``
    # is Adobe's extension for the Headline field LR specifically reads.
    iptc_blocks = ""
    if keywords:
        # ``rdf:Bag`` is an unordered keyword set; ``rdf:Seq`` would
        # imply ordering. LR treats both identically; Bag is the
        # conventional shape for keywords.
        items = "".join(
            f"          <rdf:li>{escape(str(k))}</rdf:li>\n"
            for k in keywords if str(k).strip()
        )
        if items:
            iptc_blocks += (
                "      <dc:subject>\n"
                "        <rdf:Bag>\n"
                f"{items}"
                "        </rdf:Bag>\n"
                "      </dc:subject>\n"
            )
    if description:
        # dc:description is an alt-lang Alt — LR reads the x-default
        # variant by default. We could emit per-language but that
        # adds complexity for zero gain in practice.
        iptc_blocks += (
            "      <dc:description>\n"
            "        <rdf:Alt>\n"
            f'          <rdf:li xml:lang="x-default">{escape(description)}</rdf:li>\n'
            "        </rdf:Alt>\n"
            "      </dc:description>\n"
        )
    if headline:
        iptc_blocks += (
            f"      <photoshop:Headline>{escape(headline)}</photoshop:Headline>\n"
        )

    # Build namespace declarations. Always include xmp:; conditionally
    # add dc: and photoshop: only when we're writing those blocks (the
    # XMP spec is permissive but Adobe tools warn on unused ns).
    ns_decls = ['xmlns:xmp="http://ns.adobe.com/xap/1.0/"']
    if keywords or description:
        ns_decls.append('xmlns:dc="http://purl.org/dc/elements/1.1/"')
    if headline:
        ns_decls.append('xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/"')
    ns_str = "\n        ".join(ns_decls)

    body = (
        '<?xpacket begin="﻿" id="' + _XPACKET_UUID + '"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="PixCull">\n'
        '  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '    <rdf:Description rdf:about=""\n'
        f'        {ns_str}>\n'
        f'      <xmp:Rating>{rating}</xmp:Rating>\n'
        f'{label_tag}'
        f'{iptc_blocks}'
        '    </rdf:Description>\n'
        '  </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>\n'
    )

    import tempfile

    if naming == "lightroom" and initial is not None:
        old = sidecar.read_bytes().decode("utf-8")
        body = _merge_lightroom(old, body, rating, color_label, preserve_existing)
        if body == old:
            return sidecar
    if naming == "darktable" and initial is not None:
        # Never flatten a develop history. Fill only missing fields in
        # third-party packets, leaving all other bytes untouched.
        import xml.etree.ElementTree as ET
        old = sidecar.read_bytes().decode("utf-8")
        try:
            root = ET.fromstring(old)
        except ET.ParseError as exc:
            raise ValueError("Invalid existing darktable sidecar") from exc
        patched = old if preserve_existing else _override_xmp_fields(
            old, root, rating, color_label,
        )

        def present(field):
            tag = "{http://ns.adobe.com/xap/1.0/}" + field
            return any(tag in e.attrib or e.tag == tag for e in root.iter())
        additions = "" if present("Rating") else f"<xmp:Rating>{rating}</xmp:Rating>"
        if not present("Label"):
            additions += label_tag
        if not additions:
            if patched == old:
                return sidecar
            body = patched
        else:
            head, sep, tail = patched.rpartition("</rdf:RDF>")
            if not sep:
                raise ValueError("Unsupported darktable packet")
            body = (head + '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/">'
                    + additions + "</rdf:Description>" + sep + tail)
            ET.fromstring(body)
    with tempfile.NamedTemporaryFile(dir=sidecar.parent, delete=False) as tmp:
        pending = Path(tmp.name)
        try:
            tmp.write(body.encode("utf-8"))
            tmp.close()
            if sidecar.exists():
                pending.chmod(sidecar.stat().st_mode & 0o777)
            if _sidecar_state(sidecar) != initial:
                raise ValueError("Sidecar changed during export")
            pending.replace(sidecar)
        finally:
            pending.unlink(missing_ok=True)
    return sidecar


def read_develop_settings(image_path: Path) -> dict:
    """V26.1 — parse Lightroom develop settings from the XMP sidecar.

    Returns a dict with the subset of Lr ``crs:*`` fields we can
    actually apply during a rawpy postprocess + PIL post-pass:

      ``exposure``       float, EV stops (Lr ``crs:Exposure2012``)
      ``contrast``       float, -1..+1 (mapped from Lr -100..+100)
      ``highlights``     float, -1..+1 (Lr ``crs:Highlights2012``)
      ``shadows``        float, -1..+1
      ``saturation``     float, -1..+1
      ``vibrance``       float, -1..+1 (treated as saturation for now —
                          Lr's vibrance is non-uniform per-channel;
                          we approximate with the same multiplier)
      ``temperature``    int, Kelvin (Lr ``crs:Temperature``)
      ``tint``           int, -150..+150 magenta-green

    Missing fields default to None. Returns an empty dict when:
      * the sidecar doesn't exist
      * the sidecar is unparseable
      * no Lr develop fields are present

    Pure regex parser — same approach as ``read_xmp`` for the
    rating/label case. We DON'T attempt the full crs: tone curve
    or per-channel HSL adjustments because those would require a
    real XMP parser + Lr's proprietary tone-curve math.
    """
    import re

    sidecar = image_path.with_suffix(".xmp")
    if not sidecar.exists():
        return {}
    try:
        text = sidecar.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}

    out: dict = {}

    def _attr_or_tag(key: str, scale: float = 1.0,
                       to_float: bool = True) -> object:
        # Lr writes either attribute (``crs:Exposure2012="0.50"``) or
        # tag (``<crs:Exposure2012>0.50</crs:Exposure2012>``); accept both.
        m = re.search(
            r'crs:%s(?:="([-+\d.]+)"|>([-+\d.]+)</crs:%s>)' % (key, key),
            text,
        )
        if not m:
            return None
        raw = m.group(1) or m.group(2)
        try:
            v = float(raw) * scale
        except (TypeError, ValueError):
            return None
        return v if to_float else int(v)

    # Exposure is in EV stops on the wire; Lr range is typically -5..+5
    exp = _attr_or_tag("Exposure2012")
    if exp is not None:
        out["exposure"] = exp
    # Contrast/Highlights/Shadows/Whites/Blacks are -100..+100; scale
    # to -1..+1 for the application code.
    for src, dst in [("Contrast2012",   "contrast"),
                      ("Highlights2012", "highlights"),
                      ("Shadows2012",    "shadows"),
                      ("Whites2012",     "whites"),
                      ("Blacks2012",     "blacks"),
                      ("Saturation",     "saturation"),
                      ("Vibrance",       "vibrance")]:
        v = _attr_or_tag(src, scale=0.01)
        if v is not None:
            out[dst] = max(-1.0, min(1.0, v))

    # Temperature / Tint are integers; absolute Kelvin + relative shift.
    temp = _attr_or_tag("Temperature", to_float=False)
    if temp is not None:
        out["temperature"] = int(temp)
    tint = _attr_or_tag("Tint", to_float=False)
    if tint is not None:
        out["tint"] = int(tint)

    return out


def read_xmp(image_path: Path, naming: str = "lightroom") -> dict:
    """Read existing XMP sidecar → ``{"rating": int, "color_label": str}``.

    Returns ``{"rating": 0, "color_label": ""}`` if the sidecar doesn't
    exist or is malformed — callers shouldn't have to special-case missing
    metadata. Uses a tiny regex pull rather than a full XML parser so we
    work on Lightroom-emitted sidecars that include a 200-line tag soup
    of camera-specific extensions we'd otherwise choke on.
    """
    import re  # local — read path is rarely hit

    sidecar = sidecar_path(image_path, naming)
    out = {"rating": 0, "color_label": "", "source": ""}
    if not sidecar.exists():
        return out
    try:
        text = sidecar.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out

    # Match either <xmp:Rating>5</xmp:Rating> form or attribute form
    # xmp:Rating="5" (Lightroom uses both depending on version).
    m = re.search(r"""xmp:Rating(?:\s*=\s*["'](-?\d)["']|>(-?\d)</xmp:Rating>)""", text)
    if m:
        out["rating"] = int(m.group(1) or m.group(2))
    m = re.search(
        r"""xmp:Label(?:\s*=\s*["']([^"']*)["']|>([^<]*)</xmp:Label>)""", text
    )
    if m:
        out["color_label"] = (m.group(1) or m.group(2) or "").strip()
    if out["rating"] or out["color_label"]:
        out["source"] = "xmp"
    return out


def read_c1_session_sidecar(image_path: Path) -> dict:
    """P-PRO-2 — read a Capture One Session ``.cos`` sidecar.

    C1 stores per-image metadata in either:
      a) ``.xmp`` next to the image (when "Sync sidecar XMP" is
         enabled in Preferences — same shape as Lr, handled by
         ``read_xmp`` above)
      b) ``.cos`` files in a sibling ``CaptureOne/Cache`` or
         ``CaptureOne/Settings<N>/`` folder, which is the
         session's own metadata store

    The ``.cos`` is an XML file but with a different tag scheme
    than Lr's XMP — uses ``Rating`` and ``ColorTag`` directly,
    no ``xmp:`` namespace prefix.

    Returns the same shape as ``read_xmp`` so callers can use
    either interchangeably. The ``source`` field is set to
    ``"c1_session"`` so audit logs can tell which sidecar fed
    the verdict.
    """
    import re

    out = {"rating": 0, "color_label": "", "source": ""}
    img_dir = image_path.parent
    img_name = image_path.name
    # Common C1 session layout: <session>/CaptureOne/Settings<N>/<image>.cos
    for settings_dir in img_dir.glob("CaptureOne/Settings*"):
        cos_path = settings_dir / (img_name + ".cos")
        if cos_path.is_file():
            break
    else:
        # Catalog layout (less common): <session>/CaptureOne/Cache/...
        cos_path = img_dir / "CaptureOne" / "Cache" / (img_name + ".cos")
        if not cos_path.is_file():
            return out
    try:
        text = cos_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out

    # C1 .cos rating: <Rating>5</Rating> or Rating="5"
    m = re.search(r'<Rating[^>]*>(\d)</Rating>', text) or \
        re.search(r'Rating="(\d)"', text)
    if m:
        out["rating"] = int(m.group(1))
    # C1 .cos color tag: integers 0-7 mapped to color labels
    # 0=None, 1=Red, 2=Yellow, 3=Green, 4=Blue, 5=Purple,
    # 6=Pink, 7=Orange (matches the C1 UI order)
    m = re.search(r'<ColorTag[^>]*>(\d)</ColorTag>', text) or \
        re.search(r'ColorTag="(\d)"', text)
    if m:
        tag_int = int(m.group(1))
        out["color_label"] = {
            0: "", 1: "Red", 2: "Yellow", 3: "Green", 4: "Blue",
            5: "Purple", 6: "Pink", 7: "Orange",
        }.get(tag_int, "")
    if out["rating"] or out["color_label"]:
        out["source"] = "c1_session"
    return out


def read_sidecar_any(image_path: Path) -> dict:
    """Try every supported sidecar format in priority order.

    Returns the first sidecar with non-zero rating; falls back to
    an empty result if nothing found. ``source`` field tells the
    caller which format actually had the data.

    Priority:
      1. ``.xmp``  — universal (Lr + C1 sync-xmp + Bridge)
      2. ``.cos``  — Capture One session-only fallback
    """
    out = read_xmp(image_path)
    if out.get("rating") or out.get("color_label"):
        return out
    return read_c1_session_sidecar(image_path)


# ---------------------------------------------------------------------------
# Decision → rating/label mapping. Kept here so CLI export, web demo, and
# any future bulk-export tool all agree on what "keep" means in LR-speak.
# ---------------------------------------------------------------------------
def decision_to_xmp(decision: str) -> tuple[int, str]:
    """Map pipeline decision to (stars, label).

    Mapping rationale: stars are the primary signal LR users sort by; we
    use 5 / 3 / 1 instead of 5 / 3 / 0 so cull rows still appear in
    "show ≥1 star" filters (some users prune by deleting unrated, which
    would lose them). Labels are a secondary cue — Green/Yellow/Red is
    the universal shoot-review code, and Capture One renders them as
    colored borders in the browser.
    """
    return {
        "keep":  (5, "Green"),
        "maybe": (3, "Yellow"),
        "cull":  (1, "Red"),
    }.get(decision, (0, ""))


#: v3.7 — the keyword a smart collection is built on. Public contract.
UNCERTAIN_KEYWORD = "PixCull:uncertain"

#: Where the doubt came from. `measured` outranks `self-reported`; only
#: one is ever emitted.
UNCERTAIN_MEASURED = "PixCull:uncertain:measured"
UNCERTAIN_SELF_REPORTED = "PixCull:uncertain:self-reported"

#: Below this share of agreeing draws the frame is uncertain by
#: measurement. Anything short of unanimous is doubt worth exporting —
#: two draws out of three is the model changing its mind about a
#: photograph, which is precisely what the photographer wants to see.
MEASURED_AGREEMENT_GATE = 1.0

#: Below this self-reported confidence the frame is uncertain by the
#: model's own account. Matches `consistency.CONFIDENCE_GATE`.
SELF_REPORTED_GATE = 0.7


def _uncertainty_keywords(row: dict) -> list[str]:
    """Uncertainty keywords for one row, measured signal preferred.

    Returns [] when there is no uncertainty signal at all. A frame the
    meta pass never judged is not "certain" — it is unexamined, and
    tagging it either way would put a claim in the catalogue that the
    run never made.
    """
    agree = row.get("measured_agreement")
    if isinstance(agree, (int, float)) and not isinstance(agree, bool):
        # A measurement exists. It decides, and the self-reported number
        # does not get a second vote.
        if agree < MEASURED_AGREEMENT_GATE:
            return [UNCERTAIN_KEYWORD, UNCERTAIN_MEASURED]
        return []
    inc = row.get("meta_inconsistencies")
    if (isinstance(inc, str) and inc.strip()) or \
            (isinstance(inc, (list, tuple)) and len(inc)):
        return [UNCERTAIN_KEYWORD, UNCERTAIN_SELF_REPORTED]
    conf = row.get("meta_confidence")
    if isinstance(conf, (int, float)) and not isinstance(conf, bool):
        if conf < SELF_REPORTED_GATE:
            return [UNCERTAIN_KEYWORD, UNCERTAIN_SELF_REPORTED]
    return []


# V29 — build IPTC fields from a row + advice. Centralized here so
# the /export endpoint, the CLI ``pixcull export``, and any future
# bulk tooling all emit identical metadata.
def build_iptc_fields_from_row(
    row: dict,
    *,
    advice: dict | None = None,
    face_labels: dict[int, str] | None = None,
    vertical: str | None = None,
    run_id: str | None = None,
    auto_caption: str | None = None,
) -> dict:
    """V29 — turn a result row into IPTC keyword + caption fields.

    Returns ``{keywords: [str], description: str, headline: str}``
    ready to feed into ``write_xmp``.

    Keyword scheme (all are namespaced so search is unambiguous in
    LR's keyword tree):
      ``PixCull:keep`` / ``PixCull:maybe`` / ``PixCull:cull``
      ``PixCull:scene:<scene>``
      ``PixCull:vertical:<key>``                  (only when set)
      ``PixCull:person:<label>``                  (per-face for clusters
                                                    that have user labels)
      ``PixCull:run:<run_id_prefix>``             (last 4 chars; for
                                                    grouping in LR)
    Each keyword survives a LR catalog export. Photographers can
    filter "Find: keywords contains PixCull:person:Bride" to surface
    every catalog photo where PixCull identified the bride.
    """
    decision = str(row.get("decision") or "")
    scene = str(row.get("scene") or "")
    keywords: list[str] = []

    if decision in ("keep", "maybe", "cull"):
        keywords.append(f"PixCull:{decision}")
    if scene:
        keywords.append(f"PixCull:scene:{scene}")
    if vertical:
        keywords.append(f"PixCull:vertical:{vertical}")
    if run_id:
        # Last 4 chars is short + unambiguous within a single user's
        # catalog; the full run_id would clutter LR's keyword tree.
        keywords.append(f"PixCull:run:{run_id[-4:]}")

    # v2.52 — mark the frames a cloud model judged.
    #
    # With cloud judging on by default, "which of my photos left this
    # machine" stops being a curiosity and becomes something a
    # photographer may have to answer to a client. The ☁ badge answers it
    # in our own UI; this answers it in Lightroom, where the catalog
    # actually lives and where a keyword filter is the native way to ask.
    #
    # Read from the row, not from a flag: the row records what really
    # happened on THIS photo. A run can be configured for M3 and still
    # have frames the API never saw (skipped, errored, over budget), and
    # keywording those would claim an upload that never occurred.
    _judge = str(row.get("vlm_model_name") or "")
    if str(row.get("vlm_overall_label") or "").strip():
        keywords.append("PixCull:judged-by:"
                        + (_judge.split(":", 1)[0] if ":" in _judge
                           else "cloud"))

    # v3.7 — the doubt travels with the verdict.
    #
    # `decision_to_xmp` has always sent keep/maybe/cull to Lightroom as
    # stars and a colour label. How sure the tool was never went with it,
    # so a catalogue could sort by the verdict and had no way to ask
    # "which of these was the tool unsure about" — the question a
    # photographer actually asks of a machine's cull.
    #
    # Capture One's design is the one worth copying: their "Can't tell"
    # is a TAG, and tags are Smart Album criteria. A keyword is the same
    # object in Lightroom. So this is a filterable thing in the catalogue
    # the photographer already lives in, not a badge in a window they
    # have to open separately.
    #
    # TWO keywords, deliberately. `PixCull:uncertain` is the stable one
    # to build a smart collection on. The second says where the doubt
    # came from, because they are not the same claim: `measured` is N
    # sampled draws disagreeing (v3.6), `self-reported` is the model's
    # own confidence about itself, which nothing has yet shown to predict
    # anything. Collapsing them into one tag would launder the weaker
    # signal into the stronger one's authority.
    #
    # THIS IS A PUBLIC CONTRACT. These strings end up in a third-party
    # catalogue and in smart collections the photographer built by hand.
    # Renaming one later is a migration, not a refactor.
    _unc = _uncertainty_keywords(row)
    keywords.extend(_unc)

    # Per-face person keywords. ``face_clusters`` is a list of int
    # cluster ids; ``face_labels`` is the user-supplied {cluster_id:
    # label} from V22.1. Only labeled clusters contribute keywords —
    # unlabeled "Person N" doesn't survive LR catalog filtering well.
    fc = row.get("face_clusters") or []
    if face_labels and fc:
        seen = set()
        for cid in fc:
            try:
                cid_int = int(cid)
            except (TypeError, ValueError):
                continue
            label = (face_labels.get(cid_int) or "").strip()
            if label and label not in seen:
                keywords.append(f"PixCull:person:{label}")
                seen.add(label)

    # V20 advice → caption + headline. The verdict_short string is
    # designed to be a one-liner ("保留 ✓ — 亮点: Zone V 中灰..."), so
    # use it as the headline. The fuller description joins strengths
    # + weaknesses into a paragraph (skipped when both are empty —
    # don't want a blank caption shadow).
    #
    # P2.5 — when a per-photo ``auto_caption`` was passed in, it
    # WINS over the V20 advice-derived description. The auto-caption
    # is designed to read as a journalistic sentence and is what
    # agencies / wire services expect in IPTC:Caption-Abstract. The
    # advice-derived bullets stay as a useful "verbose annotation"
    # for solo photographers via the V20 path when auto_caption is None.
    headline = ""
    description = ""
    if advice:
        headline = str(advice.get("verdict_short") or "")
    if auto_caption:
        description = auto_caption
    elif advice:
        bits: list[str] = []
        # v2.52 — the judge's own one-line reason, first.
        #
        # It lived only in scores.csv and vlm_verdicts.jsonl, so a
        # Lightroom user — the person the XMP round-trip exists for —
        # could see six axis stars and never the sentence explaining
        # them. When M3 overrode a hard-cull flag, that sentence is the
        # single most useful thing on the record.
        _why = str(row.get("vlm_overall_rationale") or "").strip()
        if _why:
            bits.append(f"◇ {_why}")
        for s in advice.get("strengths") or []:
            bits.append(f"+ {s}")
        for w in advice.get("weaknesses") or []:
            bits.append(f"- {w}")
        for sug in advice.get("suggestions") or []:
            bits.append(f"→ {sug}")
        if bits:
            description = "\n".join(bits)

    return {
        "keywords":    keywords,
        "description": description,
        "headline":    headline,
    }

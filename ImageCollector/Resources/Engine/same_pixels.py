"""Treat files that differ only in metadata as the same image (user-requested adapter change).

Two files are the same image when, after applying the EXIF orientation, their size,
pixels (compared exactly, in their own colour mode and bit depth) and colour information
(ICC profile, PNG gamma/chromaticity/sRGB, transparency, and any other PNG chunk such as
cICP) are identical. Camera data, GPS, captions, embedded thumbnails, DPI and comments are
ignored.

When in doubt the image is not matched and stays a matter for the comparison screen:
other displayed pixels or colour information, recompressed pixels, animations, and files
that cannot be decoded at their full precision (e.g. 16-bit colour PNG, HEIC).
"""
import hashlib
import io
import struct
import zlib

from PIL import Image, ImageOps

EXACT_FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}
# Decoded values of these keys change how the same pixels are displayed.
COLOUR_INFO = ("icc_profile", "gamma", "chromaticity", "srgb", "transparency", "adobe_transform")
HIGH_DEPTH_MODES = {"I;16", "I;16B", "I;16L", "I"}
# GIF application extensions that only set looping or carry XMP text.
GIF_KNOWN_APPLICATIONS = {b"NETSCAPE2.0", b"ANIMEXTS1.0", b"XMP DataXMP"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# PNG chunks that never change what is displayed, or are already compared through the
# decoded pixels, frames and COLOUR_INFO. Any other chunk (cICP, mDCV, cLLI, unknown
# ones) must be byte-identical, so new colour information is never ignored.
PNG_COMPARED_OR_METADATA = {
    b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP",
    b"acTL", b"fcTL", b"fdAT",
    b"tEXt", b"zTXt", b"iTXt", b"tIME", b"pHYs", b"eXIf",  # pHYs only with square pixels
}


def png_extra_chunks(data):
    """Chunks a PNG must share to be the same image, in order; None if the file is not a
    well-formed PNG (IHDR first, every chunk complete with a valid CRC, empty IEND last)."""
    if not data.startswith(PNG_SIGNATURE):
        return None
    extra, position, first = [], len(PNG_SIGNATURE), True
    while position + 12 <= len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        end = position + 12 + length
        if end > len(data):
            return None
        body = data[position + 8:end - 4]
        if struct.unpack(">I", data[end - 4:end])[0] != zlib.crc32(kind + body):
            return None
        if (kind == b"IHDR") != first or (first and length != 13):
            # Exactly one IHDR, first: a second one would change how the data decodes.
            return None
        first = False
        if kind == b"pHYs" and (length != 9 or body[0:4] != body[4:8]):
            # Non-square pixels change the displayed aspect ratio.
            return None
        if kind not in PNG_COMPARED_OR_METADATA:
            extra.append((kind, body))
        if kind == b"IEND":
            return extra if length == 0 and end == len(data) else None
        position = end
    return None


def jpeg_single_image(data):
    """False for multi-picture JPEGs (MPF), e.g. an HDR gain map, or a malformed header."""
    if not data.startswith(b"\xff\xd8"):
        return False
    position = 2
    while position + 4 <= len(data):
        if data[position] != 0xFF:
            return False
        marker = data[position + 1]
        if marker == 0xFF:
            position += 1
            continue
        if marker == 0xDA:  # start of scan: the header has been read
            return True
        length = struct.unpack(">H", data[position + 2:position + 4])[0]
        if length < 2 or position + 2 + length > len(data):
            return False
        if marker == 0xE2 and data[position + 4:position + 8] == b"MPF\x00":
            return False
        position += 2 + length
    return False


def gif_plain(data):
    """False when a GIF carries anything but frame control, comments, looping or XMP: an
    ICC profile (ICCRGBG1012), plain text drawn over the image, unknown extensions, or a
    block structure that cannot be followed."""
    def sub_blocks(position):
        while position < len(data):
            size = data[position]
            position += 1 + size
            if size == 0:
                return position
        return None

    if data[:6] not in (b"GIF87a", b"GIF89a") or len(data) < 13:
        return False
    position = 13
    if data[10] & 0x80:
        position += 3 * (2 << (data[10] & 7))
    while position < len(data):
        block = data[position]
        if block == 0x3B:  # trailer
            return True
        if block == 0x21 and position + 2 < len(data):
            label = data[position + 1]
            if label == 0xFF:
                if position + 14 > len(data) or data[position + 2] != 11 \
                        or data[position + 3:position + 14] not in GIF_KNOWN_APPLICATIONS:
                    return False
            elif label not in (0xF9, 0xFE):  # graphic control, comment
                return False
            position = sub_blocks(position + 2)
        elif block == 0x2C and position + 10 <= len(data):
            flags = data[position + 9]
            position += 10
            if flags & 0x80:
                position += 3 * (2 << (flags & 7))
            position = sub_blocks(position + 1)  # after the LZW minimum code size
        else:
            return False
        if position is None:
            return False
    return False


def structure_known(image, data):
    if image.format == "JPEG":
        return jpeg_single_image(data)
    if image.format == "GIF":
        return gif_plain(data)
    return True


def full_precision(image, header):
    if image.format not in EXACT_FORMATS:
        return False
    if image.format == "PNG" and header[24] > 8:
        # Pillow keeps 16 bits only for single-channel grey; colour and alpha are reduced to 8.
        return image.mode in HIGH_DEPTH_MODES
    return True


def pixel_key(image, data):
    """Exact hash of what is displayed, or None when it cannot be compared exactly."""
    if image.format not in EXACT_FORMATS:
        return None
    extra = png_extra_chunks(data) if image.format == "PNG" else []
    if extra is None or not structure_known(image, data):
        return None
    if getattr(image, "n_frames", 1) > 1 or not full_precision(image, data[:32]):
        # Animations (later frames, timing) and reduced precision are not metadata.
        return None
    image.load()
    colour = {name: image.info.get(name) for name in COLOUR_INFO}
    profile = colour.pop("icc_profile") or b""
    shown = ImageOps.exif_transpose(image)
    if shown.mode in ("P", "PA"):
        # Expanding a palette is lossless; other modes are compared as stored,
        # so 16-bit grey, CMYK and similar data are never rounded into a match.
        shown = shown.convert("RGBA")
        colour["transparency"] = None
    digest = hashlib.sha256()
    digest.update(f"{shown.mode}:{shown.size[0]}x{shown.size[1]}:{sorted(colour.items())!r}:".encode())
    digest.update(hashlib.sha256(profile).digest())
    for kind, body in extra:
        digest.update(kind + hashlib.sha256(body).digest())
    digest.update(shown.tobytes())
    return digest.hexdigest()


def data_key(data):
    with Image.open(io.BytesIO(data)) as image:
        return pixel_key(image, data)


def file_key(path):
    # Check the format from the header before reading a large file in full.
    with Image.open(path) as image:
        if image.format not in EXACT_FORMATS:
            return None
    with open(path, "rb") as file:
        return data_key(file.read())


class SamePixels:
    """Find a saved file whose pixels equal a candidate's. Keys are kept for one search."""

    def __init__(self):
        self.keys = {}

    def key_of(self, record):
        cache_key = (record["path"], record.get("sha256"))
        if cache_key not in self.keys:
            try:
                self.keys[cache_key] = file_key(record["path"])
            except Exception:
                # e.g. HEIC or a damaged file: never a match, and never an error for the search.
                self.keys[cache_key] = None
        return self.keys[cache_key]

    def matches(self, data, info, records):
        # Byte-identical files are left to the original SHA256 rule and its message.
        if any(record.get("sha256") == info["sha256"] for record in records):
            return []
        # Stored sizes are before orientation, so a pre-rotated copy may have them swapped.
        sizes = {(info["width"], info["height"]), (info["height"], info["width"])}
        same_size = [record for record in records
                     if record.get("path") and (record.get("width"), record.get("height")) in sizes]
        if not same_size:
            return []
        try:
            key = data_key(data)
        except Exception:
            return []
        if key is None:
            return []
        # The first match is enough to exclude the candidate.
        for record in same_size:
            if self.key_of(record) == key:
                return [record["path"]]
        return []

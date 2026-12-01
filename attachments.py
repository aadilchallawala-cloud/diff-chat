"""Validate explicitly attached files and adapt their contents to the two chat CLIs."""
import base64
import binascii
from io import BytesIO
from pathlib import PurePath
import re
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader

MAX_FILES = 6
MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 120_000
IMAGE_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "jpg": "image/jpeg", "webp": "image/webp"}


def document_text(raw, extension):
    if extension == "pdf":
        doc = PdfReader(BytesIO(raw), strict=False)
        if doc.is_encrypted or len(doc.pages) > 120:
            raise ValueError("Attach an unlocked PDF of up to 120 pages.")
        text = "\n".join(page.extract_text() or "" for page in doc.pages)
        if not text.strip():
            raise ValueError("This PDF has no text layer. Attach its pages as images.")
        return text
    if extension == "docx":
        with ZipFile(BytesIO(raw)) as doc:
            info = doc.getinfo("word/document.xml")
            if info.file_size > 4 * 1024 * 1024:
                raise ValueError("This document is too large. Attach a shorter excerpt.")
            xml = ElementTree.fromstring(doc.read(info))
            return "\n".join("".join(t.text or "" for t in p.findall(".//{*}t")) for p in xml.findall(".//{*}p"))
    return raw.decode("utf-8-sig")


def check_image(raw, mime):
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as img:
            if img.width * img.height > 32_000_000:
                raise ValueError("Choose an image under 32 megapixels.")
            if getattr(img, "n_frames", 1) > 1:
                raise ValueError("Choose one frame of this animated image.")
            img.verify()
    except (Image.DecompressionBombError, OSError, SyntaxError, UnidentifiedImageError) as error:
        raise ValueError(f"This {mime.split('/')[-1].upper()} image could not be read.") from error


def image_for_model(image):
    # Keep original bytes for exports. Fit large inputs inside the provider's image envelope.
    if len(image["data"]) <= 6_400_000:
        return image
    with Image.open(BytesIO(base64.b64decode(image["data"]))) as original:
        frame = ImageOps.exif_transpose(original)
        frame.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        rgba = frame.convert("RGBA")
        background = Image.new("RGB", frame.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        reduced = BytesIO()
        background.save(reduced, "JPEG", quality=87)
    return {**image, "type": "image/jpeg", "data": base64.b64encode(reduced.getvalue()).decode("ascii")}


def validate_attachments(items):
    """Canonicalize uploaded/imported records. Client-provided extracted text is never trusted."""
    if not isinstance(items, list) or len(items) > MAX_FILES:
        raise ValueError("Attach up to six files per message.")
    total = text_length = 0
    result = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid attachment.")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 255 or re.search(r'[/\\\x00-\x1f\x7f]', name):
            raise ValueError("Choose a file with a valid name.")
        data = item.get("data")
        if not isinstance(data, str) or len(data) > ((MAX_BYTES + 2) // 3) * 4:
            raise ValueError("Attachments must total 8 MB or less per message.")
        try:
            raw = base64.b64decode(data, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("Invalid attachment encoding.") from error
        total += len(raw)
        if total > MAX_BYTES:
            raise ValueError("Attachments must total 8 MB or less per message.")
        extension = PurePath(name).suffix.lower().lstrip(".")
        signature = ("image/png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else
                     "image/jpeg" if raw.startswith(b"\xff\xd8\xff") else
                     "image/webp" if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else None)
        record = {"name": name, "data": data, "size": len(raw)}
        if signature:
            check_image(raw, signature)
            record["type"] = signature
        else:
            if extension in IMAGE_TYPES or str(item.get("type", "")).startswith("image/"):
                raise ValueError("Attach a PNG, JPEG, or WebP image.")
            try:
                body = document_text(raw, extension)
            except (UnicodeDecodeError, BadZipFile, KeyError, ElementTree.ParseError) as error:
                raise ValueError("Attach a UTF-8 text file, PDF, DOCX, PNG, JPEG, or WebP.") from error
            except ValueError:
                raise
            except Exception as error:
                raise ValueError("This document could not be read. Attach its text or an image.") from error
            if "\0" in body or any(ord(c) < 9 for c in body):
                raise ValueError("This binary format is unsupported. Attach a text or image export.")
            text_length += len(body)
            if text_length > MAX_TEXT:
                raise ValueError("Attach up to 120,000 characters of text per message.")
            record.update(type={"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}.get(extension, "text/plain"), text=body)
        result.append(record)
    return result


def text_for_attachment(item):
    label = f"[Attached file: {item['name']}]"
    return label + "\n" + item["text"] if "text" in item else label


def images_for(messages):
    return [{**image_for_model(item), "message_time": message.get("timestamp", "")} for message in messages
            for item in message.get("attachments", []) if item["type"].startswith("image/")]


def display_message(message):
    if not message.get("attachments"):
        return message
    return {**message, "attachments": [{k: item[k] for k in ("name", "type", "size")} for item in message["attachments"]]}

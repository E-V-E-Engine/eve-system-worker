"""Check the artifact received from a worker before delivering it."""

import base64
import binascii
import io
import zipfile


def validated_artifact(file):
    if not isinstance(file, dict):
        return None
    filename = file.get("filename")
    content = file.get("content")
    mime = file.get("mime_type")
    if (
        not isinstance(filename, str)
        or not filename.strip()
        or filename.lower() in {".", "..", "_meta.json"}
        or any(char in filename for char in "/\\:\"<>|?*\x00\r\n")
        or not isinstance(content, str)
        or not content
        or len(content) > 28_000_000
        or not isinstance(mime, str)
        or "/" not in mime
        or any(char in mime for char in "\r\n\x00")
    ):
        return None
    try:
        data = base64.b64decode(content, validate=True)
    except (ValueError, binascii.Error):
        return None

    if not data:
        return None
    if filename.lower().endswith(".pdf") and not data.startswith(b"%PDF-"):
        return None
    if filename.lower().endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if "word/document.xml" not in archive.namelist():
                    return None
        except zipfile.BadZipFile:
            return None
    return {"filename": filename, "content": content, "mime_type": mime}

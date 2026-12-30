"""Bounded document decoder subprocess. Never log document content or exceptions."""
import io
import json
import logging
import sys
import warnings
import zipfile

MAX_TEXT = 60000
MAX_EXPANDED = 20 * 1024 * 1024
MAX_PAGES = 100
_job_handle = None


def limit_memory():
    cap = 512 * 1024 * 1024
    if sys.platform != "win32":
        import resource

        res = resource.RLIMIT_DATA if sys.platform == "darwin" else resource.RLIMIT_AS
        try:
            _soft, hard = resource.getrlimit(res)
            effective_hard = hard if hard != resource.RLIM_INFINITY and hard < cap else cap
            resource.setrlimit(res, (min(cap, effective_hard), hard if hard != resource.RLIM_INFINITY else cap))
        except (ValueError, OSError):
            pass
        return cap
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_longlong),
            ("job_time", ctypes.c_longlong),
            ("flags", wintypes.DWORD),
            ("min_ws", ctypes.c_size_t),
            ("max_ws", ctypes.c_size_t),
            ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class IO(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_ulonglong)
            for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("basic", Basic),
            ("io", IO),
            ("process_memory", ctypes.c_size_t),
            ("job_memory", ctypes.c_size_t),
            ("peak_process", ctypes.c_size_t),
            ("peak_job", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    global _job_handle
    _job_handle = kernel.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x100
    limits.process_memory = cap
    if (
        not _job_handle
        or not kernel.SetInformationJobObject(_job_handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        or not kernel.AssignProcessToJobObject(_job_handle, kernel.GetCurrentProcess())
    ):
        raise ValueError("Document parser memory limit could not be established.")
    return cap


def checked_text(text):
    if not text.strip():
        raise ValueError("No extractable text. Scanned-only documents require OCR first.")
    if len(text) > MAX_TEXT:
        raise ValueError("Document exceeds the 60,000 character extraction limit; split it first.")
    return text


def decode(name, data):
    ext = name.rsplit(".", 1)[-1].lower()
    if ext in ("png", "jpg", "jpeg", "webp"):
        from PIL import Image
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                with Image.open(io.BytesIO(data)) as image:
                    expected = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}[ext]
                    if image.format != expected or image.width * image.height > 32000000:
                        raise ValueError()
                    if getattr(image, "n_frames", 1) != 1:
                        raise ValueError()
                    image.verify()
                with Image.open(io.BytesIO(data)) as image:
                    image.load()
            return {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}[ext], ""
        except Exception:
            raise ValueError("Invalid image, mismatched format, animation, or image exceeds 32 megapixels.") from None
    if ext == "pdf":
        return "application/pdf", pdf_text(data)
    if ext == "docx":
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document", docx_text(data)
    if ext not in ("txt", "md", "csv", "json"):
        raise ValueError("Unsupported file format. Use PNG/JPEG/WebP, PDF, DOCX, TXT, MD, CSV, or JSON.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("Text files must be UTF-8.") from None
    if any(ord(c) < 32 and c not in "\t\n\r" for c in text):
        raise ValueError("Document contains binary/control data, not text.")
    text = checked_text(text)
    if ext == "json":
        try:
            json.loads(text)
        except (ValueError, RecursionError):
            raise ValueError("Invalid JSON document.") from None
    return "text/plain", text


def pdf_text(data):
    from pypdf import PdfReader, overwrite_configuration

    limits = {
        key: 4 * 1024 * 1024
        for key in (
            "maximum_declared_stream_length",
            "array_based_stream_maximum_output_length",
            "jbig2_maximum_output_length",
            "lzw_maximum_output_length",
            "run_length_maximum_output_length",
            "zlib_maximum_output_length",
            "brotli_maximum_output_length",
            "image_maximum_buffer_size",
        )
    }
    overwrite_configuration(
        **limits,
        page_tree_maximum_entries=1000,
        stream_decoding_work_maximum_length=MAX_EXPANDED,
        stream_parsing_work_maximum_count=200000,
    )
    if not data.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF document.")
    try:
        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            raise ValueError("PDF is encrypted. Upload an unencrypted copy.")
        if len(reader.pages) > MAX_PAGES:
            raise ValueError("PDF exceeds the 100 page limit; split it first.")
        pieces, total, expanded = [], 0, 0
        for i, page in enumerate(reader.pages, 1):
            contents = page.get_contents()
            expanded += len(contents.get_data()) if contents is not None else 0
            if expanded > MAX_EXPANDED:
                raise ValueError("PDF expansion limit exceeded; split it first.")
            text = page.extract_text() or ""
            if not text.strip():
                raise ValueError(f"PDF page {i} has no extractable text. Remove blank/scanned pages or run OCR first.")
            piece = f"[Page {i}]\n{text}"
            total += len(piece)
            if total > MAX_TEXT:
                raise ValueError("Document exceeds the 60,000 character extraction limit; split it first.")
            pieces.append(piece)
        return checked_text("\n\n".join(pieces))
    except ValueError:
        raise
    except Exception:
        raise ValueError("Corrupt/unsupported PDF or PDF expansion limit exceeded.") from None


def docx_text(data):
    from docx import Document
    from docx.oxml.ns import qn
    from lxml import etree

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if (
                len(infos) > 1000
                or sum(i.file_size for i in infos) > MAX_EXPANDED
                or any(
                    i.flag_bits & 1
                    or i.file_size > 8 * 1024 * 1024
                    or i.file_size > max(1, i.compress_size) * 200
                    for i in infos
                )
            ):
                raise ValueError("DOCX ZIP expansion/count/encryption limit exceeded.")
            names = {i.filename for i in infos}
            if len(names) != len(infos) or not {"[Content_Types].xml", "word/document.xml"} <= names:
                raise ValueError("Invalid DOCX package.")
            for info in infos:
                if info.filename.endswith((".xml", ".rels")):
                    xml = archive.read(info)
                    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
                        raise ValueError("Unsupported DOCX XML entities.")
            doc = Document(io.BytesIO(data))
            roots = [("[Document]", doc.element.body)]
            for name in sorted(names):
                if name.startswith("word/") and name.endswith(".xml") and name.rsplit("/", 1)[-1].startswith(
                    ("header", "footer", "footnotes", "endnotes", "comments")
                ):
                    roots.append(
                        (
                            "[" + name.rsplit("/", 1)[-1] + "]",
                            etree.fromstring(
                                archive.read(name), etree.XMLParser(resolve_entities=False, no_network=True)
                            ),
                        )
                    )
            pieces = []
            for label, root in roots:
                tokens = []
                for event, element in etree.iterwalk(root, events=("start", "end")):
                    if event == "start":
                        if element.tag == qn("w:t"):
                            tokens.append(element.text or "")
                        elif element.tag == qn("w:tab"):
                            tokens.append("\t")
                        elif element.tag in (qn("w:br"), qn("w:cr")):
                            tokens.append("\n")
                    elif element.tag in (qn("w:p"), qn("w:tr")):
                        tokens.append("\n")
                pieces.append(label + "\n" + "".join(tokens))
            text = "\n\n".join(pieces)
            if not any(t.text and t.text.strip() for _, root in roots for t in root.iter(qn("w:t"))):
                raise ValueError("DOCX has no extractable text; images are not OCRed.")
            return checked_text(text)
    except ValueError:
        raise
    except Exception:
        raise ValueError("Corrupt or unsupported DOCX document.") from None


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        limit_memory()
        payload = sys.stdin.buffer.read(10 * 1024 * 1024 + 1)
        if len(payload) > 10 * 1024 * 1024:
            raise ValueError("File exceeds 10 MiB.")
        media_type, text = decode(sys.argv[1], payload)
        result = {"media_type": media_type, "text": text}
    except ValueError as exc:
        safe = str(exc)
        prefixes = ("Invalid ", "Unsupported ", "Document ", "Text files ", "No extractable ", "PDF ", "DOCX ", "Corrupt", "File ")
        result = {"error": safe if safe.startswith(prefixes) else "Corrupt or unsupported document."}
    except Exception:
        result = {"error": "Corrupt or unsupported document."}
    sys.stdout.write(json.dumps(result, ensure_ascii=True))

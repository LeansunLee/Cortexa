"""Chat attachment context: resolve uploaded files and extract readable text.

Shared by the ordinary conversation stream and the Goal Runtime. Attachments no
longer decide which execution path a message takes; only whether any attachment
can yield text does (see :func:`attachments_usable`).

Design notes:
- Extraction never raises: every attachment resolves to a part with a status
  (``ready`` / ``unsupported`` / ``error``) so the caller can always inject a
  reference message and report honestly what was and was not readable.
- Heavy formats stay synchronous but bounded: PDF reads the text layer only (no
  OCR, no page rendering) and every file is clipped to a per-file character
  budget. Scanning/OCR remains the knowledge base pipeline's job.
- Paths are resolved from the project uploads directory, never from a hardcoded
  deployment root, and traversal outside ``uploads/chat`` is rejected.
"""

from __future__ import annotations

import html
import re
import zipfile
from contextlib import closing, nullcontext
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

ROOT = Path(__file__).resolve().parents[3]
UPLOADS_DIR = ROOT / "uploads" / "chat"

MAX_ATTACHMENTS = 5
DEFAULT_BUDGET = 6000
MIN_PER_FILE_CHARS = 500
MAX_PDF_PAGES = 20

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log",
    ".yaml", ".yml", ".xml", ".html", ".htm",
}
PDF_EXTENSIONS = {".pdf"}
DOCX_EXTENSIONS = {".docx"}
PPTX_EXTENSIONS = {".pptx"}
XLSX_EXTENSIONS = {".xlsx", ".xlsm"}
LEGACY_OFFICE_EXTENSIONS = {".doc", ".xls", ".ppt"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".tiff", ".tif"}
TEXT_MIMES = {"application/json", "application/xml"}

# Kinds that can plausibly yield text; anything else keeps the message ordinary.
USABLE_KINDS = {"text", "pdf", "docx", "pptx", "xlsx"}


class AttachmentRef(BaseModel):
    """One uploaded attachment as the client sends it back."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    url: str = Field(min_length=1, max_length=512)
    filename: str = Field(default="file", max_length=512)
    type: str = Field(default="document", max_length=32)
    mime: str = Field(default="", max_length=255)
    size: int = Field(default=0, ge=0)


class _Unsupported(Exception):
    """The format is recognized but cannot be read in this context."""


def _field(item: Any, name: str, default: Any = "") -> Any:
    if isinstance(item, dict):
        value = item.get(name, default)
    else:
        value = getattr(item, name, default)
    return default if value is None else value


def resolve_path(item: Any) -> Path | None:
    """Map an attachment URL back to its file inside ``uploads/chat``."""
    url = str(_field(item, "url", "") or "")
    prefix = "/uploads/chat/"
    if not url.startswith(prefix):
        return None
    relative = url[len(prefix):]
    # Only a bare file name is acceptable: no nesting, no traversal.
    if not relative or relative != Path(relative).name or relative.startswith("."):
        return None
    base = UPLOADS_DIR.resolve()
    path = (base / relative).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        return None
    return path


def readable_kind(item: Any) -> str:
    """Cheap classification, before any file is opened."""
    name = str(_field(item, "filename", "") or _field(item, "url", "") or "")
    mime = str(_field(item, "mime", "") or "")
    extension = Path(name).suffix.lower()
    if extension in TEXT_EXTENSIONS or mime.startswith("text/") or mime in TEXT_MIMES:
        return "text"
    if extension in PDF_EXTENSIONS or mime == "application/pdf":
        return "pdf"
    if extension in DOCX_EXTENSIONS:
        return "docx"
    if extension in PPTX_EXTENSIONS:
        return "pptx"
    if extension in XLSX_EXTENSIONS:
        return "xlsx"
    if extension in LEGACY_OFFICE_EXTENSIONS:
        return "legacy"
    if extension in IMAGE_EXTENSIONS or mime.startswith("image/"):
        return "image"
    return "unknown"


def attachments_usable(attachments: Any) -> bool:
    """True when at least one attachment can plausibly yield text."""
    return any(readable_kind(item) in USABLE_KINDS for item in (attachments or []))


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[附件内容已截断，未提供后续部分；需要时请让用户缩小范围或拆分文件]"


def _part(filename: str, status: str, text: str) -> dict:
    return {
        "filename": filename,
        "status": status,
        "usable": status == "ready",
        "text": text,
    }


def _pdf_text(path: Path) -> str:
    import pypdfium2 as pdfium

    try:
        from cortexa.data import document_preview as previews

        lock = getattr(previews, "_pdf_lock", None) or nullcontext()
    except Exception:  # preview module unavailable: extraction still works
        lock = nullcontext()

    pages: list[str] = []
    with lock:
        pdf = pdfium.PdfDocument(str(path))
        try:
            for index in range(min(len(pdf), MAX_PDF_PAGES)):
                with closing(pdf[index]) as page:
                    with closing(page.get_textpage()) as textpage:
                        pages.append(textpage.get_text_bounded().strip())
        finally:
            pdf.close()
    return "\n\n".join(f"【第 {i + 1} 页】\n{text}" for i, text in enumerate(pages) if text.strip())


def _docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8", "ignore")
    lines = []
    for chunk in re.split(r"</w:p>", xml):
        text = html.unescape("".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", chunk, re.S))).strip()
        if text:
            lines.append(text)
    return "\n".join(lines)


def _pptx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        names.sort(key=lambda name: int(re.search(r"(\d+)", name.rsplit("/", 1)[-1]).group(1)))
        lines = []
        for index, name in enumerate(names, 1):
            xml = archive.read(name).decode("utf-8", "ignore")
            runs = [html.unescape(run).strip() for run in re.findall(r"<a:t[^>]*>(.*?)</a:t>", xml, re.S)]
            body = "\n".join(run for run in runs if run)
            if body:
                lines.append(f"[幻灯片 {index}]\n{body}")
    return "\n".join(lines)


def _xlsx_text(path: Path) -> str:
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise _Unsupported("服务器缺少 Excel 解析依赖（openpyxl），无法读取该文件") from None

    workbook = load_workbook(str(path), read_only=True, data_only=True)
    try:
        lines = []
        for sheet in workbook.worksheets:
            lines.append(f"[工作表: {sheet.title}]")
            for row in sheet.iter_rows(max_row=200, values_only=True):
                cells = [str(cell) if cell is not None else "" for cell in row]
                if any(cell.strip() for cell in cells):
                    lines.append(" | ".join(cells))
    finally:
        workbook.close()
    return "\n".join(lines)


def _extract_one(item: Any, limit: int) -> dict:
    filename = str(_field(item, "filename", "file") or "file")
    kind = readable_kind(item)
    path = resolve_path(item)
    if path is None:
        return _part(filename, "error", f"[附件: {filename} — 文件已失效或无法读取，请重新上传]")

    try:
        if kind == "text":
            text = path.read_text(encoding="utf-8", errors="ignore")
            if not text.strip():
                return _part(filename, "unsupported", f"[附件: {filename} — 文件没有可读取的文字内容]")
            return _part(filename, "ready", f"[附件: {filename}]\n{_clip(text, limit)}")
        if kind == "pdf":
            text = _pdf_text(path)
            if not text.strip():
                return _part(
                    filename, "unsupported",
                    f"[附件: {filename} — PDF 没有文本层（可能是扫描件），当前不做 OCR，请提供文字版或手动说明内容]",
                )
            return _part(filename, "ready", f"[附件: {filename}]\n{_clip(text, limit)}")
        if kind == "docx":
            text = _docx_text(path)
        elif kind == "pptx":
            text = _pptx_text(path)
        elif kind == "xlsx":
            text = _xlsx_text(path)
        elif kind == "legacy":
            raise _Unsupported("旧版 Office 格式（.doc/.xls/.ppt）暂不支持解析，请转为 .docx/.xlsx/.pptx")
        elif kind == "image":
            raise _Unsupported("图片未做文字识别（OCR），当前无法读取图片内容")
        else:
            extension = path.suffix.lower() or "无扩展名"
            size = path.stat().st_size
            raise _Unsupported(
                f"文件类型为 {extension}（{size} 字节），暂不支持读取正文；"
                "以上仅为文件信息，不代表文件内容"
            )
        if not text.strip():
            return _part(filename, "unsupported", f"[附件: {filename} — 文件没有可读取的文字内容]")
        return _part(filename, "ready", f"[附件: {filename}]\n{_clip(text, limit)}")
    except _Unsupported as reason:
        return _part(filename, "unsupported", f"[附件: {filename} — {reason}]")
    except Exception as error:  # extraction must never break the turn
        return _part(filename, "error", f"[附件: {filename} — 读取失败: {error}]")


async def extract_attachments(attachments: Any, *, budget: int = DEFAULT_BUDGET) -> list[dict]:
    """Extract every attachment into a part; never raises.

    ``budget`` is the total character budget shared by all attachments, so a
    single large file cannot crowd out the rest of the turn's context. Request
    models cap how many attachments a turn may carry (``MAX_ATTACHMENTS``);
    nothing is dropped silently here.
    """
    items = list(attachments or [])
    if not items:
        return []
    per_file = max(MIN_PER_FILE_CHARS, budget // len(items))
    return [await run_in_threadpool(_extract_one, item, per_file) for item in items]


def attachment_reference(parts: list[dict]) -> str:
    """Reference text injected into the model context."""
    return "\n\n".join(part["text"] for part in parts if part.get("text"))


def attachment_status(parts: list[dict]) -> list[dict]:
    """Compact, storable summary of what each attachment contributed."""
    return [
        {"filename": part["filename"], "status": part["status"], "usable": part["usable"]}
        for part in parts
    ]


async def attachment_context(attachments: Any, *, budget: int = DEFAULT_BUDGET) -> tuple[str, list[dict]]:
    """Reference text plus per-file status for one turn."""
    parts = await extract_attachments(attachments, budget=budget)
    return attachment_reference(parts), attachment_status(parts)

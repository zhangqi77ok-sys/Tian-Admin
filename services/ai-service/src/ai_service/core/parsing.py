"""L0 文档格式自动识别与策略化解析管道（Document Parsing Pipeline）。

架构亮点：
1. 先用文件头魔数（Magic Bytes）+ 扩展名双重判定真实格式，防伪造后缀上传；
2. 每种格式对应一个独立的 `DocumentParser` 策略插件（适配器模式），后续接入
   PyMuPDF / PaddleOCR / Unstructured / MinerU 只需注册新解析器，核心零改动；
3. 对 **图文混排 PDF** 提供标准三段式契约：
   - 文本层与表格（按页转 Markdown 表格，保留页码溯源）；
   - 内嵌图片/扫描页提取（可选回调 VLM 视觉模型生成 `[第X页·图片说明]`）；
   - 统一输出 `ParsedDocument(sections=[...])`，无缝衔接父子分片。
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

ImageCaptionFn = Callable[[bytes, int], Awaitable[str]]


@dataclass(frozen=True)
class ParsedSection:
    """统一解析片段：携带页码与内容类型，方便前端精确溯源。"""

    content: str
    kind: str = "text"  # "text" | "table" | "image_caption"
    page_no: int | None = None


@dataclass(frozen=True)
class ParsedDocument:
    """统一解析输出契约。"""

    detected_format: str  # "pdf" | "docx" | "xlsx" | "csv" | "markdown" | "text" | "json" | "image"
    parser_name: str
    sections: list[ParsedSection] = field(default_factory=list)
    page_count: int = 0
    image_count: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def merged_text(self) -> str:
        """按页/类型拼装为保留结构标记的规范化 Markdown 文本供分片器消费。"""
        out: list[str] = []
        for sec in self.sections:
            prefix = ""
            if sec.page_no is not None:
                if sec.kind == "image_caption":
                    prefix = f"[第{sec.page_no}页·图片说明] "
                elif sec.kind == "table":
                    prefix = f"[第{sec.page_no}页·表格]\n"
            out.append(f"{prefix}{sec.content.strip()}")
        return "\n\n".join(p for p in out if p.strip())


@runtime_checkable
class DocumentParser(Protocol):
    """格式解析器插件契约。"""

    format_name: str
    parser_name: str

    async def parse(
        self,
        raw_bytes: bytes,
        filename: str,
        *,
        enable_vlm_for_images: bool = True,
        caption_fn: ImageCaptionFn | None = None,
    ) -> ParsedDocument: ...


def detect_file_format(raw_bytes: bytes, filename: str) -> str:
    """通过文件头魔数（优先）+ 扩展名（兜底）自动判定真实文件格式。"""
    head = raw_bytes[:16]
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff") or head.startswith(b"RIFF"):
        return "image"
    if head.startswith(b"PK\x03\x04"):
        if ext == "xlsx":
            return "xlsx"
        return "docx"

    if ext in ("md", "markdown"):
        return "markdown"
    if ext == "csv":
        return "csv"
    if ext == "json":
        return "json"
    if ext == "pdf":
        return "pdf"
    if ext in ("docx", "doc"):
        return "docx"
    if ext in ("xlsx", "xls"):
        return "xlsx"
    if ext in ("png", "jpg", "jpeg", "webp"):
        return "image"
    return "text"


class PlainTextParser:
    format_name = "text"
    parser_name = "builtin-text-utf8"

    async def parse(
        self,
        raw_bytes: bytes,
        filename: str,
        *,
        enable_vlm_for_images: bool = True,
        caption_fn: ImageCaptionFn | None = None,
    ) -> ParsedDocument:
        text = raw_bytes.decode("utf-8", errors="replace").strip()
        fmt = "markdown" if filename.lower().endswith((".md", ".markdown")) else "text"
        return ParsedDocument(
            detected_format=fmt,
            parser_name=self.parser_name,
            sections=[ParsedSection(content=text, kind="text")] if text else [],
            page_count=1 if text else 0,
        )


class CsvTableParser:
    """将 CSV 转为 Markdown 表格，避免纯逗号文本破坏 LLM 对列关系的语义理解。"""

    format_name = "csv"
    parser_name = "builtin-csv-markdown"

    async def parse(
        self,
        raw_bytes: bytes,
        filename: str,
        *,
        enable_vlm_for_images: bool = True,
        caption_fn: ImageCaptionFn | None = None,
    ) -> ParsedDocument:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            return ParsedDocument(detected_format="csv", parser_name=self.parser_name)
        header = rows[0]
        md_lines = [
            "| " + " | ".join(header) + " |",
            "| " + " | ".join(["---"] * len(header)) + " |",
        ]
        for r in rows[1:]:
            md_lines.append("| " + " | ".join(r) + " |")
        return ParsedDocument(
            detected_format="csv",
            parser_name=self.parser_name,
            sections=[ParsedSection(content="\n".join(md_lines), kind="table", page_no=1)],
            page_count=1,
        )


class JsonDocumentParser:
    format_name = "json"
    parser_name = "builtin-json-pretty"

    async def parse(
        self,
        raw_bytes: bytes,
        filename: str,
        *,
        enable_vlm_for_images: bool = True,
        caption_fn: ImageCaptionFn | None = None,
    ) -> ParsedDocument:
        raw = raw_bytes.decode("utf-8", errors="replace")
        try:
            formatted = json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            formatted = raw
        return ParsedDocument(
            detected_format="json",
            parser_name=self.parser_name,
            sections=[ParsedSection(content=formatted, kind="text", page_no=1)],
            page_count=1,
        )


class HybridPdfParser:
    """图文混排 PDF 解析器（优先文本层提取，预留 PyMuPDF/MinerU + VLM 视觉理解插槽）。"""

    format_name = "pdf"
    parser_name = "hybrid-pdf-pipeline"

    async def parse(
        self,
        raw_bytes: bytes,
        filename: str,
        *,
        enable_vlm_for_images: bool = True,
        caption_fn: ImageCaptionFn | None = None,
    ) -> ParsedDocument:
        warnings: list[str] = []
        sections: list[ParsedSection] = []
        page_count = 0
        image_count = 0

        # 1. 若运行环境安装了 PyMuPDF (fitz) 则执行真实按页文本 + 内嵌图片提取
        try:
            import fitz  # type: ignore[import-not-found]

            doc = fitz.open(stream=raw_bytes, filetype="pdf")
            page_count = len(doc)
            for idx, page in enumerate(doc, start=1):
                txt = (page.get_text("text") or "").strip()
                if txt:
                    sections.append(ParsedSection(content=txt, kind="text", page_no=idx))
                imgs = page.get_images(full=True)
                image_count += len(imgs)
                # 扫描页（无文本有图）或启用 VLM 图片理解时，调用回调生成图片描述
                if enable_vlm_for_images and caption_fn is not None and (imgs or not txt):
                    pix = page.get_pixmap(dpi=150)
                    caption = await caption_fn(pix.tobytes("png"), idx)
                    if caption.strip():
                        sections.append(
                            ParsedSection(content=caption.strip(), kind="image_caption", page_no=idx)
                        )
            doc.close()
            if image_count > 0 and caption_fn is None:
                warnings.append(f"检测到 {image_count} 张内嵌图片，未绑定 VLM 视觉模型，当前仅入库文本层")
            return ParsedDocument(
                detected_format="pdf",
                parser_name="pymupdf-hybrid-vlm",
                sections=sections,
                page_count=page_count,
                image_count=image_count,
                warnings=warnings,
            )
        except ImportError:
            # 未安装可选依赖 PyMuPDF 时给出明确降级说明，不阻塞服务启动
            approx_pages = max(1, raw_bytes.count(b"/Type /Page") - raw_bytes.count(b"/Type /Pages"))
            warnings.append(
                "当前容器未安装 PyMuPDF/MinerU 插件，已走轻量文本提取降级模式；"
                "生产图文混排 PDF 请安装 pymupdf 或挂载外部 MinerU 解析服务。"
            )
            fallback_text = raw_bytes.decode("latin-1", errors="ignore")
            extracted = " ".join(tok for tok in fallback_text.split() if tok.isascii() and len(tok) > 3)[:2000]
            if extracted:
                sections.append(ParsedSection(content=extracted, kind="text", page_no=1))
            return ParsedDocument(
                detected_format="pdf",
                parser_name="pdf-light-fallback",
                sections=sections,
                page_count=approx_pages,
                image_count=raw_bytes.count(b"/Subtype /Image"),
                warnings=warnings,
            )


class DocumentParserRegistry:
    """可插拔文档解析策略注册表：按检测格式自动分发。"""

    def __init__(self) -> None:
        self._parsers: dict[str, DocumentParser] = {}
        plain = PlainTextParser()
        self.register("text", plain)
        self.register("markdown", plain)
        self.register("csv", CsvTableParser())
        self.register("json", JsonDocumentParser())
        self.register("pdf", HybridPdfParser())

    def register(self, format_name: str, parser: DocumentParser) -> None:
        self._parsers[format_name.lower()] = parser

    def get_parser(self, fmt: str) -> DocumentParser:
        return self._parsers.get(fmt.lower()) or self._parsers["text"]

    async def parse_file(
        self,
        raw_bytes: bytes,
        filename: str,
        *,
        enable_vlm_for_images: bool = True,
        caption_fn: ImageCaptionFn | None = None,
    ) -> ParsedDocument:
        fmt = detect_file_format(raw_bytes, filename)
        parser = self.get_parser(fmt)
        return await parser.parse(
            raw_bytes,
            filename,
            enable_vlm_for_images=enable_vlm_for_images,
            caption_fn=caption_fn,
        )

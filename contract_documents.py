"""Extract searchable text from user-selected files on this machine."""

from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
MAX_DOCUMENT_TEXT = 400_000
MAX_PDF_PAGES = 160
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _pdf_sections(data):
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
    except ImportError as error:
        raise ValueError("本機尚未安裝 PDF 解析套件。可先改用 Word 或純文字檔。") from error
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("此 PDF 有密碼保護，請選擇可閱讀的副本。")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ValueError("單份 PDF 最多 160 頁，請分檔後再檢查。")
        for number, page in enumerate(reader.pages, 1):
            contents = page.get_contents()
            if contents is not None and len(contents.get_data()) > MAX_DOCUMENT_BYTES:
                yield {"label": f"第 {number} 頁", "text": ""}
                continue
            yield {"label": f"第 {number} 頁", "text": page.extract_text() or ""}
    except PyPdfError as error:
        raise ValueError("無法解析 PDF，請確認檔案完整性。") from error


def _docx_sections(data):
    with ZipFile(BytesIO(data)) as archive:
        name = "word/document.xml"
        member = archive.getinfo(name)
        if member.file_size > MAX_DOCUMENT_BYTES:
            raise ValueError("Word 正文過大，請分檔後再檢查。")
        data = archive.read(member)
        if b"<!DOCTYPE" in data.upper():
            raise ValueError("Word 正文格式異常。")
        root = ET.fromstring(data)
    body = root.find(WORD + "body")
    if body is None:
        raise ValueError("找不到 Word 文件正文。")
    paragraphs = []
    for paragraph in body.iter(WORD + "p"):
        fragments = []
        for item in paragraph.iter():
            if item.tag == WORD + "t":
                fragments.append(item.text or "")
            elif item.tag in (WORD + "tab", WORD + "br"):
                fragments.append(" ")
        paragraphs.append("".join(fragments))
    yield {"label": "Word 正文與表格", "text": "\n".join(paragraphs)}


def extract_contract(data, kind):
    if not 0 < len(data) <= MAX_DOCUMENT_BYTES:
        raise ValueError("單份文件須小於或等於 8 MB。")
    if kind not in ("pdf", "docx"):
        raise ValueError("僅接受 PDF 或 DOCX。")
    sections, unreadable = [], []
    total = 0
    try:
        for section in (_pdf_sections(data) if kind == "pdf" else _docx_sections(data)):
            if not section["text"].strip():
                unreadable.append(section["label"])
                continue
            total += len(section["text"])
            if total > MAX_DOCUMENT_TEXT:
                raise ValueError("單份文件超過 40 萬字，請分檔後再檢查。")
            sections.append(section)
    except (BadZipFile, ET.ParseError, KeyError, RuntimeError, OSError) as error:
        raise ValueError("無法讀取文件內容，請確認格式和檔案完整性。") from error
    return {"sections": sections, "unreadable": unreadable}

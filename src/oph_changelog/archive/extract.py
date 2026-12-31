"""Extract text with stable locators. No member-controlled names reach disk."""

import json
import logging
import re
import shutil
import subprocess
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from functools import cache, partial
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from bs4 import BeautifulSoup
from olefile import OleFileIO
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pypdf import PdfReader
from pypdf.errors import DependencyError, PyPdfError
from python_calamine import CalamineError, CalamineWorkbook

from ..signals import OPHTHO_EN_KEYWORDS, OPHTHO_KO_KEYWORDS

EXTRACTION_ERRORS = (
    BadZipFile,
    AttributeError,
    InvalidFileException,
    ValueError,
    RuntimeError,
    TypeError,
    KeyError,
    IndexError,
    OverflowError,
    ElementTree.ParseError,
    FileNotFoundError,
    subprocess.SubprocessError,
    PyPdfError,
    DependencyError,
    CalamineError,
)

# Names in MFDS equipment classes that need not mention the eye or specialty.
# The same names can be the only clue in a safety notice or a fee annex.
DEVICE_TERMS = (
    "엔토프토스코프",
    "방어용안경",
    "틈새등",
    "의료용입체경",
    "검영기",
    "전안부",
    "시계조사레이저",
    "입체시측정",
    "광각검사기",
    "명암순응",
    "쉬머스트립",
    "시야계",
    "안진계",
    "대비감도",
    "초자체",
    "광응고기",
    "개안기",
    "안진용전극",
    "눈확장기",
    "후방렌즈",
    "시각훈련",
    "암슬러",
    "시축검사",
)

# Discovery terms, never criteria for a clinical assertion. Keep general tables
# even when the ophthalmic signal is only present in an annex.
EYE_TERMS = (
    OPHTHO_KO_KEYWORDS
    + OPHTHO_EN_KEYWORDS
    + (
        "점안",
        "안연고",
        "안와",
        "안구",
        "안저",
        "안검",
        "누도",
        "누관",
        "누낭",
        "누점",
        "누선",
        "비루관",
        "첩모",
        "검판",
        "익상편",
        "검열반",
        "맥립종",
        "산립종",
        "외안각",
        "내안각",
        "공막이물",
        "전방천자",
        "전방세척",
        "안축장",
        "세극등",
        "섬유주",
        "여과포",
        "전방각",
        "시각유발",
        "후발백내장",
        "안진검사",
        "플루오레세인",
        "안경렌즈",
        "각막지형",
        "눈물길",
        "눈꺼풀",
        "안구돌출",
        "의안",
        "수정체",
        "시야검사",
        "시력",
        "색각",
        "시기능",
        "시광학",
        "시유발",
        "시신경",
        "눈물",
        "공막",
        "황반변성",
        "망막전위",
        "사시수술",
        "안근",
        "유리체강",
        "렌즈",
        "각결막",
        "안내삽입",
        "레이저홍채",
        "홍채",
        "굴절검사",
        "동공",
        "단안",
        "양안",
        "각도경",
        "시신경척수염",
        "산동",
        "검안",
        "외안",
        "시각장애",
        "굴절교정",
        "안내주사",
        "안내이물",
        "안내각",
        "안성형",
        "안내염",
        "아이덴젤트",
        "아멜리부",
        "비오뷰",
        "아필리부",
        "루센비에스",
        "럭스터나",
        "rpe65",
        "voretigene",
        "vegf",
        "intracameral",
        "eyelid",
        "blepha",
        "transbleph",
        "panoptix",
        "trabecul",
        "ocular",
        "lacrimal",
        "conjunctiv",
        "keratop",
        "vitrectom",
        "optic nerve",
        "visual field",
        "strabism",
        "amblyop",
        "orbital",
        "macugen",
        "dorzolamide",
        "travoprost",
        "bimatoprost",
        "latanoprost",
        "brimonidine",
    )
)
# 안과 in "대안과", 사시 in "검사시" and short ICD fragments inside product
# codes are particularly noisy in long legal documents.
_BOUNDARY = re.compile(
    r"\b(?:안과|사시(?!투주맙))|\b(?:h[0-5]\d|c05\d{3}|의안|공막|안근|외안|eye(?:pro|safe)?)\b"
)
# Preserve compounds such as 굴절부등약시 and 무산동 while excluding
# homographs in test descriptions, drug ingredients and legal boilerplate.
_CONTEXT = {
    "안검": re.compile(r"(?<!육)안검(?!색)"),
    "약시": re.compile(r"(?<![투계복제예])약시"),
    "산동": re.compile(r"산동(?!물|구|면)"),
    "렌즈": re.compile(r"(?<!프)(?<!에파비)렌즈"),
    "검안": re.compile(r"(?<!사체)(?<!시체)검안(?!서|한|하여)"),
    "안구": re.compile(r"(?<!만)안구(?!청)"),
}
_WORDS = tuple(
    dict.fromkeys(
        x.lower()
        for x in EYE_TERMS
        if x not in {"안과", "사시", "H00", "H35", "H40", "의안", "공막", "안근", "외안"}
    )
)
TERM_REVISION = sha256(
    repr(
        (_WORDS, DEVICE_TERMS, _BOUNDARY.pattern, [(k, r.pattern) for k, r in _CONTEXT.items()])
    ).encode()
).hexdigest()
NUMBER = re.compile(r"(?<!\d)((?:19|20)\d{2,3})\s*[-–]\s*(\d{1,4})\s*호")
FORMATS = {
    "alz",
    "bmp",
    "jpg",
    "jpeg",
    "png",
    "doc",
    "docx",
    "ppt",
    "pptx",
    "html",
    "htm",
    "txt",
    "xml",
    "json",
    "hwp",
    "hwpx",
    "hml",
    "pdf",
    "xls",
    "xlsx",
    "zip",
}


def terms(text: str) -> list[str]:
    text = text.lower()
    hits = {w for w in _WORDS if w in text and (w not in _CONTEXT or _CONTEXT[w].search(text))}
    # MFDS names are normally unspaced in the registry but spaced in annexes.
    compact = "".join(text.split())
    hits.update(w for w in DEVICE_TERMS if w in compact)
    return sorted(hits | {m[0] for m in _BOUNDARY.finditer(text)})


def notice_numbers(text: str) -> list[str]:
    return sorted({f"{year}-{seq}" for year, seq in NUMBER.findall(text)})


def _decode(blob: bytes) -> str:
    try:
        return blob.decode("utf-8-sig")
    except UnicodeDecodeError:
        return blob.decode("cp949", errors="replace")


def html(blob: bytes) -> BeautifulSoup:
    return BeautifulSoup(_decode(blob), "html.parser")


def clean(node) -> str:
    return " ".join(node.get_text(" ", strip=True).split())


def file_type(blob: bytes, title: str) -> str:
    ext = Path(title).suffix.lower().lstrip(".")
    if blob.startswith(b"<DOCUMENTSAFER_"):
        return "documentsafer"
    # Older HIRA scans labelled .jpg are Windows bitmaps.
    if blob.startswith(b"BM") and int.from_bytes(blob[2:6], "little") == len(blob):
        return "image"
    if blob.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        return "image"
    if blob.startswith(b"%PDF-"):
        return "pdf"
    # Older safety letters use the HWP 3.0 stream, before OLE containers.
    if blob.startswith(b"HWP Document File V3.00"):
        return "hwp"
    if re.search(rb"<HWPML(?:\s|>)", blob[:4096]) and blob.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(
        (b"<?xml", b"<!DOCTYPE HWPML", b"<HWPML")
    ):
        return "hml"
    if blob.startswith(b"ALZ\x01"):
        return "alz"
    if blob.startswith(b"PK\x03\x04"):
        with ZipFile(BytesIO(blob), metadata_encoding="cp949") as z:
            names = set(z.namelist())
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "Contents/content.hpf" in names or "Contents/section0.xml" in names:
                return "hwpx"
            if "word/document.xml" in names or "ppt/presentation.xml" in names:
                return "office"
        return "zip"
    if blob.startswith(b"\xd0\xcf\x11\xe0"):
        # The legacy boards omit extensions and even label workbooks as PDFs.
        # Look at root streams so an embedded Word object cannot change the type.
        try:
            with OleFileIO(BytesIO(blob)) as compound:
                for stream, kind in (
                    ("FileHeader", "hwp"),
                    ("WordDocument", "doc"),
                    ("PowerPoint Document", "ppt"),
                    ("Workbook", "xls"),
                    ("Book", "xls"),
                ):
                    if compound.exists(stream):
                        return kind
        except OSError:
            pass  # Give the format-specific reader a chance with a damaged directory.
        return {"doc": "doc", "ppt": "ppt", "xls": "xls", "xlsx": "xls"}.get(ext, "hwp")
    if ext == "json" and blob.lstrip().startswith(b"{") and "mebItemInfo" in json.loads(blob):
        return "json"
    if ext == "txt" and b"\x00" not in blob and not blob.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        return "txt"
    if ext in FORMATS - {"html", "htm", "xml"}:
        raise ValueError("unexpected_attachment_body")
    if ext == "xml":
        return "xml"
    if re.search(rb"<(?:!doctype html|html|table|div|article|body)\b", blob[:4096], re.IGNORECASE):
        return "html"
    raise ValueError("unknown_format")


def _sheets(blob, fmt):
    try:
        book = CalamineWorkbook.from_filelike(BytesIO(blob))
    except CalamineError:
        if fmt != "xlsx":
            raise
        # Some legacy MFDS XLSX files omit the part Calamine uses for
        # format detection but are readable through the OOXML relationships.
        with closing(load_workbook(BytesIO(blob), read_only=True, data_only=True)) as fallback:
            for sheet in fallback:
                yield sheet.title, 0, sheet.iter_rows(values_only=True)
        return
    with book:
        for name in book.sheet_names:
            sheet = book.get_sheet_by_name(name, load_merged_cells=False)
            if sheet.start is not None:
                yield name, sheet.start[1], sheet.iter_rows()


@cache
def ocr_available():
    if not shutil.which("tesseract") or not shutil.which("pdftoppm"):
        return False
    languages = subprocess.run(["tesseract", "--list-langs"], capture_output=True, check=False)
    return {b"kor", b"eng"}.issubset(languages.stdout.splitlines())


def _poppler_text(blob, n):
    return subprocess.check_output(
        ["pdftotext", "-layout", "-f", str(n), "-l", str(n), "-", "-"],
        input=blob,
        timeout=60,
        stderr=subprocess.DEVNULL,
    ).decode(errors="replace")


def _ocr(blob, page=None):
    # Rasterise one page at a time. Retain the original, never an OCR-derived PDF.
    if page:
        blob = subprocess.check_output(
            [
                "pdftoppm",
                "-scale-to",
                "2400",
                "-gray",
                "-f",
                str(page),
                "-l",
                str(page),
                "-singlefile",
                "-",
            ],
            input=blob,
            timeout=60,
            stderr=subprocess.DEVNULL,
        )
    return subprocess.check_output(
        ["tesseract", "stdin", "stdout", "-l", "kor+eng"],
        input=blob,
        timeout=90,
        stderr=subprocess.DEVNULL,
    ).decode()


OCR_RETRY = {"image_only", "ocr_timeout", "ocr_failed"}


def recognize(blob, page=None):
    """Keep a failed scan local to its page, even in a long casebook."""
    if not ocr_available():
        return "", "image_only"
    try:
        text = _ocr(blob, page)
    except subprocess.TimeoutExpired:
        return "", "ocr_timeout"
    except (FileNotFoundError, subprocess.CalledProcessError):
        return "", "ocr_failed"
    return (text, None) if text.strip() else ("", "ocr_no_text")


def _members(blob, fmt):
    if fmt == "zip":
        with ZipFile(BytesIO(blob), metadata_encoding="cp949") as bundle:
            for member in bundle.infolist():
                if not member.is_dir():
                    yield member.filename, member.file_size, partial(bundle.read, member)
        return
    # Legacy MFDS change orders include ALZip bundles. Select by numeric index
    # and pipe to stdout. Archive-supplied paths must never become local files.
    with TemporaryDirectory() as folder:
        path = Path(folder) / "order.alz"
        path.write_bytes(blob)
        run = partial(
            subprocess.check_output, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120
        )
        index = json.loads(run(["lsar", "-j", "-nr", "-e", "cp949", path]))
        for entry in index["lsarContents"]:
            if entry.get("XADIsDirectory"):
                continue
            if entry.get("XADIsEncrypted") or entry.get("XADIsLink"):
                raise ValueError("unsupported_member")
            command = ["unar", "-nr", "-q", "-o", "-", "-e", "cp949", "-i", path, str(entry["XADIndex"])]
            yield entry["XADFileName"], entry["XADFileSize"], partial(run, command)


# A partially readable bundle must still expose failures for individual members.
def chunks(blob: bytes, fmt: str, errors: list, prefix="", depth=0) -> Iterator[tuple[str, str]]:
    if fmt in ("zip", "alz"):
        if depth >= 3:
            raise ValueError("nested_archive_limit")
        for name, size, read in _members(blob, fmt):
            if name.startswith("__MACOSX/") or Path(name).name.lower() in {".ds_store", "desktop.ini"}:
                continue
            path = prefix + normalize("NFC", name)
            try:
                if size > 256 * 1024 * 1024:
                    raise ValueError("large_member")
                raw = read()
                kind = file_type(raw, path)
                extracted = False
                before = len(errors)
                for locator, body in chunks(raw, kind, errors, path + "#", depth + 1):
                    extracted |= bool(body.strip())
                    yield locator, body
                if not extracted and len(errors) == before:
                    errors.append([path, "no_text"])
            except EXTRACTION_ERRORS as exc:
                errors.append(
                    [
                        path,
                        str(exc)
                        if isinstance(exc, ValueError)
                        and str(exc)
                        in (
                            "large_member",
                            "unknown_format",
                            "nested_archive_limit",
                        )
                        else type(exc).__name__,
                    ]
                )
    elif fmt == "documentsafer":
        errors.append([prefix or fmt, "protected_document"])
    elif fmt == "doc":
        if shutil.which("textutil"):
            args = [
                "textutil",
                "-format",
                "doc",
                "-convert",
                "txt",
                "-encoding",
                "UTF-8",
                "-stdin",
                "-stdout",
                "-noload",
            ]
        else:
            args = ["antiword", "-"]
        text = subprocess.check_output(args, input=blob, timeout=60, stderr=subprocess.DEVNULL)
        yield prefix + "doc", text.decode()
    elif fmt == "ppt":
        text = subprocess.check_output(
            ["tika", "--text", "--maxEmbeddedDepth=0", "-"],
            input=blob,
            timeout=120,
            stderr=subprocess.DEVNULL,
        )
        yield prefix + "ppt", text.decode()
    elif fmt == "office":
        with ZipFile(BytesIO(blob)) as bundle:
            for name in bundle.namelist():
                if name == "word/document.xml" or re.fullmatch(r"ppt/slides/slide\d+.xml", name):
                    yield (
                        prefix + name,
                        " ".join(ElementTree.fromstring(bundle.read(name)).itertext()),
                    )
    elif fmt in ("xls", "xlsx"):
        for name, offset, rows in _sheets(blob, fmt):
            lines = []
            for n, row in enumerate(rows, 1):
                cells = [
                    ""
                    if x is None
                    else str(int(x))
                    if isinstance(x, float) and x.is_integer()
                    else str(x).replace("\n", " ").replace("\t", " ").replace("\r", " ")
                    for x in row
                ]
                lines.append("\t" * offset + "\t".join(cells).rstrip())
                if n % 250 == 0:
                    yield f"{prefix}{name}!{n - 249}:{n}", "\n".join(lines)
                    lines.clear()
            if lines:
                yield f"{prefix}{name}!{n - len(lines) + 1}:{n}", "\n".join(lines)
    elif fmt == "hml":
        # Some .hwp attachments are HWPML. The TAIL includes binary data,
        # and a generic XML text dump would index the encoded payload.
        for n, section in enumerate(ElementTree.fromstring(blob).findall("./BODY/SECTION"), 1):
            yield f"{prefix}section[{n}]", "\n".join("".join(c.itertext()) for c in section.iter("CHAR"))
    elif fmt in ("hwp", "hwpx"):
        if fmt == "hwpx":
            with ZipFile(BytesIO(blob)) as package:
                manifest = "META-INF/manifest.xml"
                if manifest in package.namelist() and b"encryption-data" in package.read(manifest):
                    errors.append([prefix or fmt, "encrypted_document"])
                    return
        with TemporaryDirectory() as folder:
            path = Path(folder) / ("document." + fmt)
            path.write_bytes(blob)
            for action in ("export-text", "export-tables"):
                out = subprocess.check_output(
                    ["rhwp", action, "--json", path],
                    timeout=120,
                    stderr=subprocess.DEVNULL,
                )
                data = json.loads(out)
                for page in data.get("pages", []):
                    yield f"{prefix}page[{page['page']}]", page["text"]
                for table in data.get("tables", []):
                    yield (
                        f"{prefix}table[{table['index']}]",
                        "\n".join(
                            f"{cell['row']},{cell['col']}\t{cell['text']}" for cell in table["cells"]
                        ),
                    )
    elif fmt == "pdf":
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        # eMedi sometimes sends an entire 8 KiB buffer for the last partial
        # read. Only discard a proven repeat after the last trailer for parsing.
        block = 8192
        end = blob.rfind(b"%%EOF", -block)
        if end >= block and len(blob) % block == 0:
            tail = end + len(b"%%EOF")
            if blob[tail:] == blob[tail - block : -block]:
                blob = blob[:tail]
        for n, page in enumerate(PdfReader(BytesIO(blob)).pages, 1):
            try:
                text = page.extract_text()
            except PyPdfError:
                # Some safety letters exceed pypdf's per-stream token limit.
                # Use a separate local reader for that page; keep pypdf's limits.
                text = _poppler_text(blob, n)
            else:
                # A malformed ToUnicode map can yield lone UTF-16 surrogates.
                text = re.sub(r"[\ud800-\udfff]", "\ufffd", text)
                # Unsupported CMaps can silently replace all digits. If the
                # second reader is unavailable, retain the partially readable page.
                if "\ufffd" in text:
                    try:
                        other = _poppler_text(blob, n)
                        if other.strip() and "\ufffd" not in other:
                            text = other
                    except (FileNotFoundError, subprocess.SubprocessError) as exc:
                        errors.append([f"{prefix}p.{n}", type(exc).__name__])
            # A page of only replacement characters still needs OCR.
            if text.replace("\ufffd", "").strip():
                if "\ufffd" in text:
                    errors.append([f"{prefix}p.{n}", "unmapped_glyph"])
                yield f"{prefix}p.{n}", text
            elif (
                text.strip()
                or ("/Resources" in page and page["/Resources"].get("/XObject"))
                or (
                    "/Contents" in page
                    and (stream := page.get_contents()) is not None
                    and stream.get_data().strip()
                )
            ):
                # Some scanned notices draw all glyphs as paths, with no XObjects.
                recognized, error = recognize(blob, n)
                if error:
                    errors.append([f"{prefix}p.{n}", error])
                else:
                    yield f"{prefix}ocr:p.{n}", recognized
    elif fmt == "image":
        recognized, error = recognize(blob)
        if error:
            errors.append([prefix + "image", error])
        else:
            yield prefix + "ocr:image", recognized
    elif fmt == "json":
        # Index permit fields, not company contacts or incident reports.
        fields = json.loads(blob)["mebItemInfo"]
        for field in (
            "meddevItemSeq",
            "meddevItemNo",
            "itemName",
            "meaClassNo",
            "brandName",
            "mebTypeName",
            "grade",
            "permitDate",
            "cancelwithdwDate",
            "usePurpose",
        ):
            if fields.get(field):
                yield prefix + "mebItemInfo." + field, str(fields[field])
    elif fmt == "txt":
        text = _decode(blob)
        if "\ufffd" in text:
            errors.append([prefix or fmt, "unmapped_glyph"])
        yield prefix + "txt", text
    elif fmt == "xml":
        yield prefix + "xml", " ".join(ElementTree.fromstring(blob).itertext())
    else:
        soup = html(blob)
        editions = Counter()
        for link in soup.select("#hist_list a[data-docdata]"):
            stamp = clean(link)
            editions[stamp] += 1
            if editions[stamp] > 1:
                stamp += f"[{editions[stamp]}]"
            try:
                version = ElementTree.fromstring(link["data-docdata"])
                # Some MFDS editions put the entire indication in an ARTICLE
                # title. Insert headings in document order before reading text.
                for node in version.iter():
                    if node.tag in ("SECTION", "ARTICLE") and (title := node.get("title")):
                        node.text = f"{title} {node.text or ''}"
                if text := " ".join(" ".join(version.itertext()).split()):
                    yield prefix + stamp, text
                else:
                    errors.append([stamp, "no_label_text"])
            except ElementTree.ParseError:
                errors.append([stamp, "invalid_label"])
        main = (
            soup.select_one(
                ".viewCont, .tbl_view, .board_view, #view, #con_body, #content, article, #ptcpAdmPpVo, .bbs_view01, main"
            )
            or soup
        )
        for el in main.select("script,style,nav,footer,.prev_next,.board_pager"):
            el.decompose()
        yield prefix + "html", clean(main)

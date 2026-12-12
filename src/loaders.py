"""各種ドキュメント形式のテキスト抽出および UTF-8(BOMなし)・LF 出力."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path


class DocumentLoadError(Exception):
    """非対応形式や読み取り不能時の例外."""


@dataclass(frozen=True)
class ExtractedDocument:
    """抽出済みテキストと文字コード・改行コード正規化結果."""

    text: str
    source_encoding: str
    source_newline: str
    encoding_converted: bool
    newline_converted: bool
    conversion_summary: str


def _detect_newline_style(raw_text: str) -> tuple[str, bool]:
    """デコード済み文字列の改行コード種別と LF 変換要否を判定する."""
    has_crlf = "\r\n" in raw_text
    without_crlf = raw_text.replace("\r\n", "")
    has_cr = "\r" in without_crlf
    has_lf = "\n" in without_crlf

    if has_crlf and (has_lf or has_cr):
        return "混在 (CRLF/LF)", True
    if has_crlf:
        return "CRLF", True
    if has_cr:
        return "CR", True
    if has_lf:
        return "LF", False
    return "なし", False


def _build_conversion_summary(
    source_encoding: str,
    source_newline: str,
    encoding_converted: bool,
    newline_converted: bool,
) -> str:
    """画面表示用の控えめな変換過程・結果サマリを生成する."""
    parts: list[str] = []
    if encoding_converted:
        if source_encoding == "UTF-8 (BOMあり)":
            parts.append("UTF-8 (BOM) → UTF-8 (BOMなし)")
        else:
            parts.append(f"{source_encoding} → UTF-8")
    if newline_converted:
        parts.append(f"{source_newline} → LF")
    if parts:
        return "変換: " + " / ".join(parts)
    if source_encoding.startswith("バイナリ"):
        return "入力: UTF-8 / LF（抽出済み）"
    return "入力: UTF-8 / LF（変換なし）"


def _read_text_with_info(path: Path) -> ExtractedDocument:
    raw = path.read_bytes()
    decoded: str | None = None
    source_encoding = ""
    encoding_converted = False

    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            decoded = raw.decode("utf-8-sig")
            source_encoding = "UTF-8 (BOMあり)"
            encoding_converted = True
        except UnicodeDecodeError:
            decoded = None

    if decoded is None:
        for enc, label, converted in (
            ("utf-8", "UTF-8", False),
            ("cp932", "Shift-JIS", True),
        ):
            try:
                decoded = raw.decode(enc)
                source_encoding = label
                encoding_converted = converted
                break
            except UnicodeDecodeError:
                continue

    if decoded is None:
        raise DocumentLoadError(f"文字コードを判別できませんでした: {path.name}")

    source_newline, newline_converted = _detect_newline_style(decoded)
    normalized = decoded.replace("\r\n", "\n").replace("\r", "\n")
    summary = _build_conversion_summary(
        source_encoding,
        source_newline,
        encoding_converted,
        newline_converted,
    )
    return ExtractedDocument(
        text=normalized,
        source_encoding=source_encoding,
        source_newline=source_newline,
        encoding_converted=encoding_converted,
        newline_converted=newline_converted,
        conversion_summary=summary,
    )


def extract_text_with_info(path: Path) -> ExtractedDocument:
    """対象ファイルからテキストと文字コード・改行コード変換情報を抽出する."""
    ext = path.suffix.lower()

    if ext == ".txt":
        return _read_text_with_info(path)

    if ext == ".csv":
        doc = _read_text_with_info(path)
        reader = csv.reader(io.StringIO(doc.text))
        lines = ["\t".join(row) for row in reader]
        return ExtractedDocument(
            text="\n".join(lines),
            source_encoding=doc.source_encoding,
            source_newline=doc.source_newline,
            encoding_converted=doc.encoding_converted,
            newline_converted=doc.newline_converted,
            conversion_summary=doc.conversion_summary,
        )

    if ext == ".docx":
        try:
            import docx  # type: ignore
        except ImportError as exc:
            raise DocumentLoadError("python-docx がインストールされていません。") from exc

        doc = docx.Document(str(path))
        parts: list[str] = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    parts.append("\t".join(cells))
        joined = "\n".join(parts)
        nl, nl_conv = _detect_newline_style(joined)
        normalized = joined.replace("\r\n", "\n").replace("\r", "\n")
        return ExtractedDocument(
            text=normalized,
            source_encoding="バイナリ (DOCX)",
            source_newline=nl,
            encoding_converted=False,
            newline_converted=nl_conv,
            conversion_summary=_build_conversion_summary("バイナリ (DOCX)", nl, False, nl_conv),
        )

    if ext == ".xlsx":
        try:
            import openpyxl  # type: ignore
        except ImportError as exc:
            raise DocumentLoadError("openpyxl がインストールされていません。") from exc

        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        parts = []
        try:
            for sheet in wb.worksheets:
                parts.append(f"[Sheet: {sheet.title}]")
                for row in sheet.iter_rows(values_only=True):
                    vals = ["" if v is None else str(v) for v in row]
                    if any(v.strip() for v in vals):
                        parts.append("\t".join(vals))
        finally:
            wb.close()
        joined = "\n".join(parts)
        nl, nl_conv = _detect_newline_style(joined)
        normalized = joined.replace("\r\n", "\n").replace("\r", "\n")
        return ExtractedDocument(
            text=normalized,
            source_encoding="バイナリ (XLSX)",
            source_newline=nl,
            encoding_converted=False,
            newline_converted=nl_conv,
            conversion_summary=_build_conversion_summary("バイナリ (XLSX)", nl, False, nl_conv),
        )

    if ext == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore
        except ImportError as exc:
            raise DocumentLoadError("pypdf がインストールされていません。") from exc

        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        joined = "\n\n".join(p for p in pages if p)
        if not joined.strip():
            raise DocumentLoadError(
                f"テキストを抽出できませんでした（スキャン画像 PDF の可能性があります）: {path.name}"
            )
        nl, nl_conv = _detect_newline_style(joined)
        normalized = joined.replace("\r\n", "\n").replace("\r", "\n")
        return ExtractedDocument(
            text=normalized,
            source_encoding="バイナリ (PDF)",
            source_newline=nl,
            encoding_converted=False,
            newline_converted=nl_conv,
            conversion_summary=_build_conversion_summary("バイナリ (PDF)", nl, False, nl_conv),
        )

    raise DocumentLoadError(f"未対応のファイル形式です: {ext}")


def extract_text(path: Path) -> str:
    """対象ファイルからプレーンテキストを抽出する."""
    return extract_text_with_info(path).text


def write_utf8_lf(path: Path, text: str) -> None:
    """UTF-8 (BOMなし) ・改行コード LF で書き出す."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(normalized)

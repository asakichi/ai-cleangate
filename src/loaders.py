"""各種ドキュメント形式のテキスト抽出および UTF-8(BOMなし)・LF 出力."""

from __future__ import annotations

from collections.abc import Callable
import csv
import io
from dataclasses import dataclass
from pathlib import Path

from src.common import (
    decode_text_bytes,
    normalize_newlines_lf,
    write_utf8_lf,  # noqa: F401 - 公開 API として再エクスポート
)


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
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise DocumentLoadError(f"ファイルを読み取れませんでした: {path.name} ({exc})") from exc
    try:
        decoded, source_encoding, encoding_converted = decode_text_bytes(raw, source_name=path.name)
    except ValueError as exc:
        raise DocumentLoadError(str(exc)) from exc

    source_newline, newline_converted = _detect_newline_style(decoded)
    normalized = normalize_newlines_lf(decoded)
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


def _build_binary_document(joined_text: str, source_encoding: str) -> ExtractedDocument:
    """バイナリ形式（DOCX / XLSX / PDF）から抽出したテキストを LF 正規化して返す."""
    nl, nl_conv = _detect_newline_style(joined_text)
    normalized = normalize_newlines_lf(joined_text)
    return ExtractedDocument(
        text=normalized,
        source_encoding=source_encoding,
        source_newline=nl,
        encoding_converted=False,
        newline_converted=nl_conv,
        conversion_summary=_build_conversion_summary(source_encoding, nl, False, nl_conv),
    )


def _load_csv_document(path: Path) -> ExtractedDocument:
    doc = _read_text_with_info(path)
    try:
        reader = csv.reader(io.StringIO(doc.text))
        lines = ["\t".join(row) for row in reader]
    except csv.Error as exc:
        raise DocumentLoadError(f"CSV ファイルの解析に失敗しました: {path.name} ({exc})") from exc
    return ExtractedDocument(
        text="\n".join(lines),
        source_encoding=doc.source_encoding,
        source_newline=doc.source_newline,
        encoding_converted=doc.encoding_converted,
        newline_converted=doc.newline_converted,
        conversion_summary=doc.conversion_summary,
    )


def _load_docx_document(path: Path) -> ExtractedDocument:
    try:
        import docx  # type: ignore
    except ImportError as exc:
        raise DocumentLoadError("python-docx がインストールされていません。") from exc

    try:
        doc = docx.Document(str(path))
        parts: list[str] = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    parts.append("\t".join(cells))
    except Exception as exc:
        raise DocumentLoadError(f"Word (.docx) ファイルが破損しているか読み取れません: {path.name}") from exc
    return _build_binary_document("\n".join(parts), "バイナリ (DOCX)")


def _load_xlsx_document(path: Path) -> ExtractedDocument:
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:
        raise DocumentLoadError("openpyxl がインストールされていません。") from exc

    try:
        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        parts: list[str] = []
        try:
            for sheet in wb.worksheets:
                parts.append(f"[Sheet: {sheet.title}]")
                for row in sheet.iter_rows(values_only=True):
                    vals = ["" if v is None else str(v) for v in row]
                    if any(v.strip() for v in vals):
                        parts.append("\t".join(vals))
        finally:
            wb.close()
    except Exception as exc:
        raise DocumentLoadError(f"Excel (.xlsx) ファイルが破損しているか読み取れません: {path.name}") from exc
    return _build_binary_document("\n".join(parts), "バイナリ (XLSX)")


def _load_pdf_document(path: Path) -> ExtractedDocument:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise DocumentLoadError("pypdf がインストールされていません。") from exc

    try:
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except Exception as exc:
        raise DocumentLoadError(f"PDF ファイルが破損しているか読み取れません: {path.name}") from exc

    joined = "\n\n".join(p for p in pages if p)
    if not joined.strip():
        raise DocumentLoadError(
            f"テキストを抽出できませんでした（スキャン画像 PDF の可能性があります）: {path.name}"
        )
    return _build_binary_document(joined, "バイナリ (PDF)")


_EXTENSION_LOADERS: dict[str, Callable[[Path], ExtractedDocument]] = {
    ".txt": _read_text_with_info,
    ".csv": _load_csv_document,
    ".docx": _load_docx_document,
    ".xlsx": _load_xlsx_document,
    ".pdf": _load_pdf_document,
}


def extract_text_with_info(path: Path) -> ExtractedDocument:
    """対象ファイルからテキストと文字コード・改行コード変換情報を抽出する."""
    ext = path.suffix.lower()
    loader = _EXTENSION_LOADERS.get(ext)
    if loader is None:
        raise DocumentLoadError(f"未対応のファイル形式です: {ext}")
    return loader(path)


def extract_text(path: Path) -> str:
    """対象ファイルからプレーンテキストを抽出する."""
    return extract_text_with_info(path).text

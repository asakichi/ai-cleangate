"""各種ドキュメント形式のテキスト抽出および UTF-8(BOMなし)・LF 出力."""

from __future__ import annotations

import csv
import io
from pathlib import Path


class DocumentLoadError(Exception):
    """非対応形式や読み取り不能時の例外."""


def _read_text_with_fallback(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp932"):
        try:
            text = raw.decode(enc)
            return text.replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            continue
    raise DocumentLoadError(f"文字コードを判別できませんでした: {path.name}")


def extract_text(path: Path) -> str:
    """対象ファイルからプレーンテキストを抽出する."""
    ext = path.suffix.lower()

    if ext == ".txt":
        return _read_text_with_fallback(path)

    if ext == ".csv":
        text = _read_text_with_fallback(path)
        reader = csv.reader(io.StringIO(text))
        lines = ["\t".join(row) for row in reader]
        return "\n".join(lines)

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
        return "\n".join(parts)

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
        return "\n".join(parts)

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
        return joined.replace("\r\n", "\n").replace("\r", "\n")

    raise DocumentLoadError(f"未対応のファイル形式です: {ext}")


def write_utf8_lf(path: Path, text: str) -> None:
    """UTF-8 (BOMなし) ・改行コード LF で書き出す."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(normalized)

"""シェルスクリプト検証テスト群の共通ヘルパー（bash 検出・埋め込み Python ヒアドキュメント抽出）."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess
import sys


def find_usable_bash() -> str | None:
    """WSL スタブ (system32\\bash.exe) を避けて、実際に bash -n 実行可能な bash パスを返す."""
    candidates: list[str] = []
    if sys.platform == "win32":
        for p in (
            Path(r"C:\Program Files\Git\bin\bash.exe"),
            Path(r"C:\Program Files\Git\usr\bin\bash.exe"),
            Path(r"C:\Program Files (x86)\Git\bin\bash.exe"),
        ):
            if p.is_file():
                candidates.append(str(p))
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        candidates.append(found)

    for exe in candidates:
        try:
            probe = subprocess.run([exe, "-c", "exit 0"], capture_output=True, timeout=10)
            if probe.returncode == 0:
                return exe
        except OSError:
            continue
    return None


def extract_python_heredoc(sh_text: str, func_name: str) -> str:
    """シェルスクリプト内の指定関数に含まれる python3 ヒアドキュメント (PYEOF) を抽出する."""
    m_func = re.search(rf"^{re.escape(func_name)}\(\)\s*\{{", sh_text, flags=re.MULTILINE)
    assert m_func is not None, f"Function not found: {func_name}"
    tail = sh_text[m_func.end() :]
    m_py = re.search(r"<<\s*'PYEOF'[^\n]*\n(.*?)\nPYEOF\b", tail, flags=re.DOTALL)
    assert m_py is not None, f"PYEOF heredoc not found in {func_name}"
    return m_py.group(1)


def extract_all_python_heredocs(sh_text: str) -> list[str]:
    """シェルスクリプト内のすべての 'PYEOF' / 'PY' ヒアドキュメントを抽出する."""
    blocks: list[str] = []
    for tag in ("PYEOF", "PY"):
        for m in re.finditer(rf"<<\s*'{tag}'[^\n]*\n(.*?)\n{tag}\b", sh_text, flags=re.DOTALL):
            blocks.append(m.group(1))
    return blocks


def extract_all_python_inline_snippets(sh_text: str) -> list[str]:
    """シェルスクリプト内の単一引用符 `python3 -c '...'` スニペットを全抽出する."""
    return [
        m.group(1)
        for m in re.finditer(r"python3\s+-c\s+'([^']*)'", sh_text, flags=re.DOTALL)
    ]

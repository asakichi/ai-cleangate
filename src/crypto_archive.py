"""認証付き暗号化アーカイブ共通基盤（scrypt + AES-256-GCM + 安全 tar + SHA-256 サイドカー）.

audit_and_auth_spec.md §8.4（任意暗号化辞書出力）・§8.5（故障 BCP 暗号化バックアップ）の共通 SSOT。
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import io
import json
from pathlib import Path, PurePosixPath
import secrets
import struct
import tarfile
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from src.common import (
    atomic_write_bytes,
    compute_bytes_sha256,
    compute_file_sha256,
    parse_sha256_sidecar_text,
)
from src.config import MAX_PASSPHRASE_LENGTH, MIN_PASSPHRASE_LENGTH

ARCHIVE_MAGIC = b"CGBKP001"
ARCHIVE_FORMAT_VERSION = 1
VALID_ARCHIVE_TYPES = ("bcp_backup", "dict_export")

SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 32
NONCE_BYTES = 12

# DoS / パストラバーサル / 展開爆弾に対する境界上限
MAX_ARCHIVE_FILE_BYTES = 512 * 1024 * 1024  # 512 MiB
MAX_HEADER_BYTES = 64 * 1024
MAX_SCRYPT_N = 2**18
MAX_SCRYPT_R = 8
MAX_SCRYPT_P = 4
MAX_SCRYPT_MEM_BYTES = 256 * 1024 * 1024  # 256 MiB
MAX_ARCHIVE_MEMBERS = 200
MAX_TOTAL_EXTRACTED_BYTES = 512 * 1024 * 1024  # 512 MiB


class CryptoArchiveError(ValueError):
    """暗号化アーカイブの作成・検証・復号・展開に関するエラー."""


@dataclass(frozen=True)
class EncryptedArchiveResult:
    """暗号化アーカイブ＋.sha256 サイドカーの出力結果."""

    archive_path: Path
    sha256_path: Path
    archive_sha256: str
    archive_size: int
    file_count: int


def write_sha256_sidecar(target_path: Path, *, digest: str | None = None) -> tuple[Path, str]:
    """sha256sum -c 互換の .sha256 サイドカーファイルを UTF-8（BOM なし・LF）で原子的に書き出す."""
    target = Path(target_path)
    actual = (digest or compute_file_sha256(target)).strip().lower()
    sidecar = Path(f"{target}.sha256")
    atomic_write_bytes(sidecar, f"{actual}  {target.name}\n".encode("utf-8"))
    return sidecar, actual


def parse_sha256_sidecar(sidecar_path: Path) -> str:
    """sha256sum -c 形式または単体ハッシュの .sha256 ファイルから 64 桁 hex を取り出す."""
    path = Path(sidecar_path)
    if not path.is_file():
        raise CryptoArchiveError(f"整合性検証用の .sha256 ファイルが見つかりません: {path.name}")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CryptoArchiveError(f".sha256 ファイルの読み込みに失敗しました: {exc}") from exc
    try:
        return parse_sha256_sidecar_text(raw, source_name=path.name)
    except ValueError as exc:
        raise CryptoArchiveError(str(exc)) from exc


def _require_strict_int(obj: dict[str, Any], key: str, *, error_message: str) -> int:
    """JSON ヘッダから真偽値・null・文字列を排除した厳格な int 値を取り出す."""
    val = obj.get(key)
    if isinstance(val, bool) or not isinstance(val, int):
        raise CryptoArchiveError(error_message)
    return val


def _verify_digest_against_sidecar(
    target_path: Path,
    actual_sha256: str,
    *,
    required: bool = True,
    expected_sha256: str | None = None,
) -> tuple[str, bool]:
    """算出済み SHA-256 を期待値または隣接 .sha256 と定数時間照合する."""
    target = Path(target_path)
    if expected_sha256 is not None:
        exp = expected_sha256.strip().lower()
        if len(exp) != 64 or any(c not in "0123456789abcdef" for c in exp):
            raise CryptoArchiveError("指定された SHA-256 の形式が不正です。")
        if not hmac.compare_digest(actual_sha256, exp):
            raise CryptoArchiveError("ファイルの SHA-256 が一致しません（破損または改ざんの疑い）。")
        return actual_sha256, True

    sidecar = Path(f"{target}.sha256")
    if not sidecar.is_file():
        if required:
            raise CryptoArchiveError(
                f"整合性検証ファイル（{sidecar.name}）が見つかりません。アーカイブと .sha256 を同じフォルダへ配置してください。"
            )
        return actual_sha256, False

    expected = parse_sha256_sidecar(sidecar)
    if not hmac.compare_digest(actual_sha256, expected):
        raise CryptoArchiveError(
            f"ファイルの SHA-256 が {sidecar.name} と一致しません（破損または改ざんの疑い）。"
        )
    return actual_sha256, True


def verify_sha256_sidecar(
    target_path: Path,
    *,
    required: bool = True,
    expected_sha256: str | None = None,
) -> tuple[str, bool]:
    """対象ファイルの SHA-256 を算出し、期待値または隣接 .sha256 と定数時間照合する."""
    target = Path(target_path)
    if not target.is_file():
        raise CryptoArchiveError(f"対象ファイルが見つかりません: {target}")
    actual = compute_file_sha256(target)
    return _verify_digest_against_sidecar(
        target,
        actual,
        required=required,
        expected_sha256=expected_sha256,
    )


def validate_passphrase(passphrase: str) -> str:
    """バックアップ・暗号化辞書用のパスフレーズ強度を検証する（案A①: 最低 12 文字以上）."""
    if not isinstance(passphrase, str) or not passphrase.strip():
        raise CryptoArchiveError("パスフレーズを入力してください。")
    if len(passphrase) < MIN_PASSPHRASE_LENGTH:
        raise CryptoArchiveError(
            f"パスフレーズは {MIN_PASSPHRASE_LENGTH} 文字以上で入力してください（現在 {len(passphrase)} 文字）。"
        )
    if len(passphrase) > MAX_PASSPHRASE_LENGTH:
        raise CryptoArchiveError(
            f"パスフレーズは {MAX_PASSPHRASE_LENGTH} 文字以内で入力してください。"
        )
    return passphrase


def _derive_key(
    passphrase: str,
    salt: bytes,
    *,
    n: int = SCRYPT_N,
    r: int = SCRYPT_R,
    p: int = SCRYPT_P,
) -> bytes:
    maxmem = max(64 * 1024 * 1024, 256 * r * n)
    return hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=maxmem,
        dklen=SCRYPT_DKLEN,
    )


def _normalize_member_relpath(rel_path: str) -> str:
    cleaned = rel_path.replace("\\", "/").strip()
    if not cleaned or cleaned.startswith("/") or ":" in cleaned:
        raise CryptoArchiveError(f"不正なアーカイブ内パスです: {rel_path}")
    pure = PurePosixPath(cleaned)
    parts = pure.parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise CryptoArchiveError(f"不正なアーカイブ内パスです: {rel_path}")
    return "/".join(parts)


def encrypt_directory_to_archive(
    source_dir: Path,
    output_archive_path: Path,
    passphrase: str,
    *,
    archive_type: str,
) -> EncryptedArchiveResult:
    """ディレクトリ配下の通常ファイル群を tar.gz + AES-256-GCM で暗号化し .sha256 と共に出力する."""
    validate_passphrase(passphrase)
    if archive_type not in VALID_ARCHIVE_TYPES:
        raise CryptoArchiveError(f"未対応の archive_type です: {archive_type}")

    src_root = Path(source_dir).resolve()
    if not src_root.is_dir():
        raise CryptoArchiveError(f"アーカイブ元ディレクトリが存在しません: {src_root}")

    # 1. tar.gz をメモリ上で決定論的に構築（サブディレクトリ symlink 経由の src_root 外混入も遮断）
    tar_buf = io.BytesIO()
    file_count = 0
    with tarfile.open(fileobj=tar_buf, mode="w:gz", compresslevel=6) as tf:
        for file_path in sorted(src_root.rglob("*")):
            if not file_path.is_file() or file_path.is_symlink():
                continue
            resolved_file = file_path.resolve()
            try:
                resolved_file.relative_to(src_root)
            except ValueError as exc:
                raise CryptoArchiveError(
                    f"アーカイブ元ディレクトリ外のシンボリックリンク先を検出しました: {file_path.name}"
                ) from exc
            rel = _normalize_member_relpath(file_path.relative_to(src_root).as_posix())
            data = resolved_file.read_bytes()
            info = tarfile.TarInfo(name=rel)
            info.size = len(data)
            info.mode = 0o600
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            tf.addfile(info, io.BytesIO(data))
            file_count += 1

    if file_count == 0:
        raise CryptoArchiveError("暗号化対象のファイルが 1 件もありません。")

    plaintext = tar_buf.getvalue()

    # 2. scrypt 鍵導出 + AES-256-GCM（ヘッダ全体を AAD として認証）
    salt = secrets.token_bytes(SALT_BYTES)
    nonce = secrets.token_bytes(NONCE_BYTES)
    key = _derive_key(passphrase, salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)

    header_obj: dict[str, Any] = {
        "format_version": ARCHIVE_FORMAT_VERSION,
        "archive_type": archive_type,
        "kdf": "scrypt",
        "scrypt_n": SCRYPT_N,
        "scrypt_r": SCRYPT_R,
        "scrypt_p": SCRYPT_P,
        "salt_hex": salt.hex(),
        "nonce_hex": nonce.hex(),
        "cipher": "AES-256-GCM",
    }
    header_bytes = json.dumps(header_obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    aad = ARCHIVE_MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)

    out_path = Path(output_archive_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    blob = aad + ciphertext
    archive_sha256 = compute_bytes_sha256(blob)
    atomic_write_bytes(out_path, blob)

    sha_path, _ = write_sha256_sidecar(out_path, digest=archive_sha256)
    return EncryptedArchiveResult(
        archive_path=out_path,
        sha256_path=sha_path,
        archive_sha256=archive_sha256,
        archive_size=len(blob),
        file_count=file_count,
    )


def _parse_and_validate_archive_blob(
    blob: bytes,
    *,
    expected_archive_type: str,
) -> tuple[bytes, bytes, int, int, int, bytes, bytes]:
    """暗号化アーカイブ blob のマジック・ヘッダ・KDF パラメータを検証し展開用要素を返す."""
    min_prefix = len(ARCHIVE_MAGIC) + 4
    if len(blob) < min_prefix + 16 or not blob.startswith(ARCHIVE_MAGIC):
        raise CryptoArchiveError("AI CleanGate 暗号化アーカイブ形式ではありません。")

    (header_len,) = struct.unpack(">I", blob[len(ARCHIVE_MAGIC) : min_prefix])
    if header_len == 0 or header_len > MAX_HEADER_BYTES or min_prefix + header_len + 16 > len(blob):
        raise CryptoArchiveError("暗号化アーカイブのヘッダが破損しています。")

    header_end = min_prefix + header_len
    aad = blob[:header_end]
    header_bytes = blob[min_prefix:header_end]
    ciphertext = blob[header_end:]

    try:
        header = json.loads(header_bytes.decode("utf-8"))
        if not isinstance(header, dict):
            raise ValueError("header is not dict")
    except (UnicodeDecodeError, ValueError) as exc:
        raise CryptoArchiveError("暗号化アーカイブのヘッダ解析に失敗しました。") from exc

    format_version = _require_strict_int(
        header,
        "format_version",
        error_message="未対応の暗号化アーカイブ版数です。",
    )
    if format_version != ARCHIVE_FORMAT_VERSION:
        raise CryptoArchiveError("未対応の暗号化アーカイブ版数です。")
    actual_type = header.get("archive_type")
    if not isinstance(actual_type, str) or actual_type != expected_archive_type:
        raise CryptoArchiveError(
            f"アーカイブ種別が一致しません（期待: {expected_archive_type} / 実際: {actual_type or '不明'}）。"
        )
    if header.get("kdf") != "scrypt" or header.get("cipher") != "AES-256-GCM":
        raise CryptoArchiveError("未対応の暗号方式です。")

    n_val = _require_strict_int(header, "scrypt_n", error_message="暗号化パラメータが破損しています。")
    r_val = _require_strict_int(header, "scrypt_r", error_message="暗号化パラメータが破損しています。")
    p_val = _require_strict_int(header, "scrypt_p", error_message="暗号化パラメータが破損しています。")
    salt_hex = header.get("salt_hex")
    nonce_hex = header.get("nonce_hex")
    if not isinstance(salt_hex, str) or not isinstance(nonce_hex, str):
        raise CryptoArchiveError("暗号化パラメータが破損しています。")
    try:
        salt = bytes.fromhex(salt_hex)
        nonce = bytes.fromhex(nonce_hex)
    except ValueError as exc:
        raise CryptoArchiveError("暗号化パラメータが破損しています。") from exc

    if (
        n_val < 1024
        or n_val > MAX_SCRYPT_N
        or (n_val & (n_val - 1)) != 0
        or not (1 <= r_val <= MAX_SCRYPT_R)
        or not (1 <= p_val <= MAX_SCRYPT_P)
        or (128 * r_val * n_val) > MAX_SCRYPT_MEM_BYTES
        or len(salt) != SALT_BYTES
        or len(nonce) != NONCE_BYTES
    ):
        raise CryptoArchiveError("暗号化パラメータが許容範囲外です。")

    return aad, ciphertext, n_val, r_val, p_val, salt, nonce


def _extract_tar_safely(plaintext: bytes, dest_root: Path) -> list[str]:
    """復号済み tar.gz をストリーミング展開し、DoS・パストラバーサル・失敗時掃除を保証する."""
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []
    created_files: list[Path] = []
    seen_paths: set[str] = set()
    member_count = 0
    total_bytes = 0

    try:
        # r|gz ストリーミング展開により、gzip/tar 爆弾を全解凍前にメンバー単位で即時遮断する
        with tarfile.open(fileobj=io.BytesIO(plaintext), mode="r|gz") as tf:
            for member in tf:
                member_count += 1
                if member_count > MAX_ARCHIVE_MEMBERS:
                    raise CryptoArchiveError("アーカイブ内のファイル数が上限を超えています。")
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    raise CryptoArchiveError(f"安全でないファイル種別が含まれています: {member.name}")
                if member.isdir():
                    continue
                if not member.isreg():
                    raise CryptoArchiveError(f"通常ファイル以外の要素が含まれています: {member.name}")

                rel = _normalize_member_relpath(member.name)
                if rel in seen_paths:
                    raise CryptoArchiveError(f"アーカイブ内に重複パスが含まれています: {rel}")
                seen_paths.add(rel)

                if member.size < 0 or total_bytes + member.size > MAX_TOTAL_EXTRACTED_BYTES:
                    raise CryptoArchiveError("展開後サイズが許容上限を超えています。")

                out_file = (dest_root / rel).resolve()
                try:
                    out_file.relative_to(dest_root)
                except ValueError as exc:
                    raise CryptoArchiveError(f"不正な展開先パスを検出しました: {member.name}") from exc

                src_stream = tf.extractfile(member)
                if src_stream is None:
                    raise CryptoArchiveError(f"アーカイブ要素の読み出しに失敗しました: {rel}")

                out_file.parent.mkdir(parents=True, exist_ok=True)
                if not out_file.exists():
                    created_files.append(out_file)
                written = 0
                with out_file.open("wb") as dst_fp:
                    while True:
                        chunk = src_stream.read(65536)
                        if not chunk:
                            break
                        written += len(chunk)
                        total_bytes += len(chunk)
                        if total_bytes > MAX_TOTAL_EXTRACTED_BYTES:
                            raise CryptoArchiveError("展開後サイズが許容上限を超えています。")
                        dst_fp.write(chunk)
                if written != member.size:
                    raise CryptoArchiveError(f"アーカイブ要素のサイズが一致しません: {rel}")
                extracted.append(rel)
    except tarfile.TarError as exc:
        for created in created_files:
            try:
                created.unlink(missing_ok=True)
            except OSError:
                pass
        raise CryptoArchiveError(f"復号後アーカイブの展開に失敗しました: {exc}") from exc
    except BaseException:
        for created in created_files:
            try:
                created.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    if not extracted:
        raise CryptoArchiveError("アーカイブ内に展開可能なファイルがありません。")
    return extracted


def decrypt_archive_to_directory(
    archive_path: Path,
    dest_dir: Path,
    passphrase: str,
    *,
    expected_archive_type: str,
    verify_sidecar: bool = True,
    expected_sha256: str | None = None,
) -> tuple[str, list[str]]:
    """暗号化アーカイブを検証・復号し、安全チェック付きで dest_dir へ展開する.

    Returns:
        (archive_sha256, extracted_relative_paths)
    """
    if not isinstance(passphrase, str) or not passphrase:
        raise CryptoArchiveError("復号用パスフレーズを入力してください。")
    if expected_archive_type not in VALID_ARCHIVE_TYPES:
        raise CryptoArchiveError(f"未対応の archive_type です: {expected_archive_type}")

    src = Path(archive_path)
    if not src.is_file():
        raise CryptoArchiveError(f"対象ファイルが見つかりません: {src}")

    # 単一ハンドルから上限付き 1 回読込した blob に対してハッシュ検証と復号を連続実行（TOCTOU 回避）
    try:
        with src.open("rb") as fp:
            blob = fp.read(MAX_ARCHIVE_FILE_BYTES + 1)
    except OSError as exc:
        raise CryptoArchiveError(f"アーカイブファイルの読み込みに失敗しました: {exc}") from exc
    if len(blob) > MAX_ARCHIVE_FILE_BYTES:
        raise CryptoArchiveError("アーカイブファイルサイズが許容上限（512 MiB）を超えています。")

    archive_sha256, _ = _verify_digest_against_sidecar(
        src,
        compute_bytes_sha256(blob),
        required=verify_sidecar,
        expected_sha256=expected_sha256,
    )

    aad, ciphertext, n_val, r_val, p_val, salt, nonce = _parse_and_validate_archive_blob(
        blob,
        expected_archive_type=expected_archive_type,
    )

    key = _derive_key(passphrase, salt, n=n_val, r=r_val, p=p_val)
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise CryptoArchiveError("パスフレーズが正しくないか、アーカイブが破損・改ざんされています。") from exc

    extracted = _extract_tar_safely(plaintext, Path(dest_dir).resolve())
    return archive_sha256, extracted

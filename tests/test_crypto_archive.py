"""src/crypto_archive.py の境界上限・攻撃防御・本番 KDF 定数検証テスト."""

from __future__ import annotations

import io
import json
from pathlib import Path
import secrets
import struct
import tarfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pytest

import src.auth as auth_mod
import src.crypto_archive as ca_mod
from src.crypto_archive import (
    ARCHIVE_FORMAT_VERSION,
    ARCHIVE_MAGIC,
    MAX_HEADER_BYTES,
    NONCE_BYTES,
    SALT_BYTES,
    SCRYPT_P,
    SCRYPT_R,
    CryptoArchiveError,
    _derive_key,
    decrypt_archive_to_directory,
    encrypt_directory_to_archive,
    write_sha256_sidecar,
)


def _build_custom_archive(
    out_path: Path,
    passphrase: str,
    tar_builder,
    *,
    header_overrides: dict | None = None,
) -> Path:
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
        tar_builder(tf)
    salt = secrets.token_bytes(SALT_BYTES)
    nonce = secrets.token_bytes(NONCE_BYTES)
    n_val = ca_mod.SCRYPT_N
    header = {
        "format_version": ARCHIVE_FORMAT_VERSION,
        "archive_type": "bcp_backup",
        "kdf": "scrypt",
        "scrypt_n": n_val,
        "scrypt_r": SCRYPT_R,
        "scrypt_p": SCRYPT_P,
        "salt_hex": salt.hex(),
        "nonce_hex": nonce.hex(),
        "cipher": "AES-256-GCM",
    }
    if header_overrides:
        header.update(header_overrides)
    key = _derive_key(passphrase, salt, n=n_val, r=SCRYPT_R, p=SCRYPT_P)
    header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    aad = ARCHIVE_MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes
    ct = AESGCM(key).encrypt(nonce, tar_buf.getvalue(), aad)
    out_path.write_bytes(aad + ct)
    write_sha256_sidecar(out_path)
    return out_path


@pytest.mark.production_kdf
def test_production_kdf_constants_and_roundtrip(tmp_path: Path) -> None:
    """本番 KDF 定数が想定強度を維持しており、本番コストで PIN 認証とアーカイブ暗号化/復号が成功すること."""
    assert auth_mod.SCRYPT_N == 16384
    assert auth_mod.SCRYPT_R == 8
    assert auth_mod.SCRYPT_P == 1
    assert auth_mod.PBKDF2_ITERATIONS == 600_000
    assert ca_mod.SCRYPT_N == 32768
    assert ca_mod.SCRYPT_R == 8
    assert ca_mod.SCRYPT_P == 1

    # 本番コスト scrypt での PIN ハッシュ・検証ラウンドトリップ
    salt, pin_hash = auth_mod.hash_pin("4829")
    assert auth_mod.verify_pin_hash("4829", salt, pin_hash) is True
    assert auth_mod.verify_pin_hash("0000", salt, pin_hash) is False

    # 本番コスト scrypt でのアーカイブ暗号化・復号ラウンドトリップ
    src = tmp_path / "prod_src"
    src.mkdir()
    (src / "payload.txt").write_text("production-kdf-ok", encoding="utf-8")
    arc = tmp_path / "prod.cgbackup"
    pw = "Production-Kdf-Pass-2027!"
    enc = encrypt_directory_to_archive(src, arc, pw, archive_type="bcp_backup")
    assert enc.file_count == 1
    out = tmp_path / "prod_out"
    _, extracted = decrypt_archive_to_directory(arc, out, pw, expected_archive_type="bcp_backup")
    assert extracted == ["payload.txt"]
    assert (out / "payload.txt").read_text(encoding="utf-8") == "production-kdf-ok"


def test_crypto_archive_dos_limits_members_bytes_and_header(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MAX_ARCHIVE_MEMBERS・MAX_TOTAL_EXTRACTED_BYTES（展開爆弾）・MAX_HEADER_BYTES の遮断を検証."""
    pw = "Strong-Dos-Test-Pass-2027!"

    # 1. メンバー数上限超過
    monkeypatch.setattr(ca_mod, "MAX_ARCHIVE_MEMBERS", 3)

    def _build_too_many(tf: tarfile.TarFile) -> None:
        for i in range(4):
            info = tarfile.TarInfo(name=f"f{i}.txt")
            data = b"ok"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))

    arc_many = _build_custom_archive(tmp_path / "many.cgbackup", pw, _build_too_many)
    out_many = tmp_path / "out_many"
    with pytest.raises(CryptoArchiveError, match="ファイル数が上限"):
        decrypt_archive_to_directory(arc_many, out_many, pw, expected_archive_type="bcp_backup")

    # 2. 展開サイズ上限超過（gzip 展開爆弾防御）
    monkeypatch.setattr(ca_mod, "MAX_ARCHIVE_MEMBERS", 200)
    monkeypatch.setattr(ca_mod, "MAX_TOTAL_EXTRACTED_BYTES", 1024)

    def _build_bomb(tf: tarfile.TarFile) -> None:
        data = b"A" * 4096
        info = tarfile.TarInfo(name="bomb.bin")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    arc_bomb = _build_custom_archive(tmp_path / "bomb.cgbackup", pw, _build_bomb)
    with pytest.raises(CryptoArchiveError, match="展開後サイズ"):
        decrypt_archive_to_directory(arc_bomb, tmp_path / "out_bomb", pw, expected_archive_type="bcp_backup")

    # 3. ヘッダサイズ上限超過
    oversized = ARCHIVE_MAGIC + struct.pack(">I", MAX_HEADER_BYTES + 1) + b"{" * (MAX_HEADER_BYTES + 32)
    arc_hdr = tmp_path / "big_hdr.cgbackup"
    arc_hdr.write_bytes(oversized)
    write_sha256_sidecar(arc_hdr)
    with pytest.raises(CryptoArchiveError, match="ヘッダが破損"):
        decrypt_archive_to_directory(arc_hdr, tmp_path / "out_hdr", pw, expected_archive_type="bcp_backup")


def test_crypto_archive_rejects_duplicate_paths_symlinks_non_pow2_scrypt_and_empty_tar(
    tmp_path: Path,
) -> None:
    """重複パス・ハードリンク・非2の冪乗 scrypt_n・空アーカイブをすべて拒否すること."""
    pw = "Strong-Defense-Pass-2027!"

    # 1. 重複メンバーパス
    def _build_dup(tf: tarfile.TarFile) -> None:
        for _ in range(2):
            info = tarfile.TarInfo(name="dup.txt")
            info.size = 2
            tf.addfile(info, io.BytesIO(b"ab"))

    arc_dup = _build_custom_archive(tmp_path / "dup.cgbackup", pw, _build_dup)
    with pytest.raises(CryptoArchiveError, match="重複パス"):
        decrypt_archive_to_directory(arc_dup, tmp_path / "out_dup", pw, expected_archive_type="bcp_backup")

    # 2. ハードリンク / FIFO 拒否
    def _build_hardlink(tf: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name="evil_link")
        info.type = tarfile.LNKTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)

    arc_lnk = _build_custom_archive(tmp_path / "lnk.cgbackup", pw, _build_hardlink)
    with pytest.raises(CryptoArchiveError, match="安全でないファイル種別"):
        decrypt_archive_to_directory(arc_lnk, tmp_path / "out_lnk", pw, expected_archive_type="bcp_backup")

    # 3. 空 tar（ディレクトリのみ）拒否
    def _build_empty(tf: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name="emptydir")
        info.type = tarfile.DIRTYPE
        tf.addfile(info)

    arc_empty = _build_custom_archive(tmp_path / "empty.cgbackup", pw, _build_empty)
    with pytest.raises(CryptoArchiveError, match="展開可能なファイルがありません"):
        decrypt_archive_to_directory(arc_empty, tmp_path / "out_empty", pw, expected_archive_type="bcp_backup")

    # 4. 非 2 の冪乗 scrypt_n 拒否
    bad_hdr = {
        "format_version": 1,
        "archive_type": "bcp_backup",
        "kdf": "scrypt",
        "cipher": "AES-256-GCM",
        "scrypt_n": 3000,
        "scrypt_r": 8,
        "scrypt_p": 1,
        "salt_hex": "00" * SALT_BYTES,
        "nonce_hex": "00" * NONCE_BYTES,
    }
    hb = json.dumps(bad_hdr).encode("utf-8")
    arc_n = tmp_path / "bad_n.cgbackup"
    arc_n.write_bytes(ARCHIVE_MAGIC + struct.pack(">I", len(hb)) + hb + b"\x00" * 32)
    write_sha256_sidecar(arc_n)
    with pytest.raises(CryptoArchiveError, match="許容範囲外"):
        decrypt_archive_to_directory(arc_n, tmp_path / "out_n", pw, expected_archive_type="bcp_backup")

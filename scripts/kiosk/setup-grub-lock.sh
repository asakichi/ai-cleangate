#!/usr/bin/env bash
# AI CleanGate キオスク化 (M2): GRUB2 ブートローダ保護＆認証付き保守非常口セットアップ
#
# - /etc/grub.d/40_custom へ PBKDF2-SHA512 スーパーユーザー設定を配置（0700 保護）
# - /etc/grub.d/10_linux の通常 Ubuntu 起動エントリー（gnulinux-simple）のみへ --unrestricted を付与
#   （Advanced options / recovery 側へは絶対に付与しない）
# - /etc/grub.d/41_cleangate_maintenance を update-grub 実行時に最新カーネル・GRUB_CMDLINE_LINUX・
#   実 UUID/ルートを動的解決して出力するスクリプトとして配置（--users cg-admin 認証必須）
# - update-grub 後に /boot/grub/grub.cfg（0600 保護）を自動検証し、異常時は即ロールバック
#
# Usage:
#   sudo bash scripts/kiosk/setup-grub-lock.sh enable [--superuser cg-admin] [--hash-file /path/to/hash.txt]
#   sudo bash scripts/kiosk/setup-grub-lock.sh disable
#   sudo bash scripts/kiosk/setup-grub-lock.sh status

set -euo pipefail

BACKUP_DIR="/etc/cleangate/backups"
GRUB_40="/etc/grub.d/40_custom"
GRUB_10="/etc/grub.d/10_linux"
GRUB_41_MAINT="/etc/grub.d/41_cleangate_maintenance"
GRUB_CFG="/boot/grub/grub.cfg"

SUPERUSER="cg-admin"
HASH_FILE=""

MARKER_BEGIN="# --- AI CleanGate GRUB Lock BEGIN ---"
MARKER_END="# --- AI CleanGate GRUB Lock END ---"

usage() {
  cat <<'EOF'
AI CleanGate GRUB2 ブートローダ保護スクリプト (setup-grub-lock.sh)

使い方:
  sudo bash scripts/kiosk/setup-grub-lock.sh enable [--superuser cg-admin] [--hash-file <path>]
      GRUB2 に PBKDF2 パスワードを設定し、通常起動のみ --unrestricted（無人起動維持）、
      e/c/リカバリーモードは認証必須化する。あわせて動的カーネル解決型の認証付き保守非常口を追加する。

  sudo bash scripts/kiosk/setup-grub-lock.sh disable
      初期バックアップから GRUB2 設定を復元し、update-grub を再実行する。

  sudo bash scripts/kiosk/setup-grub-lock.sh status
      GRUB2 パスワード保護・--unrestricted・保守非常口の状態を表示する。
EOF
}

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "[ERROR] root 権限が必要です。sudo を付けて実行してください。" >&2
    exit 1
  fi
}

patch_10_linux_unrestricted() {
  local target_file="$1"
  python3 - "$target_file" <<'PYEOF'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

# 1. Ubuntu/Debian 10_linux 標準の通常起動 menuentry 行（gnulinux-simple を含む行のみ対象）
patched_count = 0
already_count = 0
out_lines = []

for line in lines:
    if "menuentry " in line and "gnulinux-simple-" in line and "recovery" not in line.lower():
        if "--unrestricted" in line:
            already_count += 1
            out_lines.append(line)
            continue
        if "${CLASS}" in line:
            new_line = line.replace("${CLASS}", "--unrestricted ${CLASS}", 1)
            out_lines.append(new_line)
            patched_count += 1
            continue
        # ${CLASS} が無い変種の場合は menuentry_id_option 直前へ付与
        m_id = re.search(r"(\\\$menuentry_id_option|\$menuentry_id_option)", line)
        if m_id:
            idx = m_id.start()
            new_line = line[:idx] + "--unrestricted " + line[idx:]
            out_lines.append(new_line)
            patched_count += 1
            continue
    out_lines.append(line)

if already_count > 0 and patched_count == 0:
    print("already_patched")
    sys.exit(0)

if patched_count > 0:
    path.write_text("".join(out_lines), encoding="utf-8", newline="\n")
    print(f"patched_simple_entries={patched_count}")
    sys.exit(0)

# 2. 代替形式: linux_entry() 内の type != simple 分岐で else 側（simple）のみへ変数注入
text = "".join(lines)
if 'CG_UNRESTRICTED_OPT="--unrestricted"' in text:
    print("already_patched")
    sys.exit(0)

branch_pat = re.compile(
    r'^(?P<indent>[ \t]*)if \[ (?:"x\$type"|x"?\$type"?) != (?:"xsimple"|x"?simple"?) \] ; then\n',
    re.MULTILINE,
)
m = branch_pat.search(text)
if m:
    indent = m.group("indent")
    inject = (
        f'{indent}CG_UNRESTRICTED_OPT=""\n'
        f'{indent}if [ "x$type" = "xsimple" ] ; then\n'
        f'{indent}  CG_UNRESTRICTED_OPT="--unrestricted"\n'
        f'{indent}fi\n'
    )
    updated = text[: m.start()] + inject + text[m.start() :]
    # 該当 linux_entry 内の通常 menuentry 行（CLASS 参照箇所）へ ${CG_UNRESTRICTED_OPT} を追加
    updated, n_sub = re.subn(
        r'(\bmenuentry\s+[^\n]*?)(\$\{CLASS\})',
        r'\1${CG_UNRESTRICTED_OPT} \2',
        updated,
        count=1,
    )
    if n_sub > 0:
        path.write_text(updated, encoding="utf-8", newline="\n")
        print("patched_type_simple")
        sys.exit(0)

print("ERROR: 10_linux の通常起動 menuentry パターンを認識できませんでした。", file=sys.stderr)
sys.exit(2)
PYEOF
}

verify_generated_grub_cfg() {
  local cfg_path="$1"
  local superuser="$2"
  python3 - "$cfg_path" "$superuser" <<'PYEOF'
from pathlib import Path
import re
import sys

cfg_path = Path(sys.argv[1])
superuser = sys.argv[2]
text = cfg_path.read_text(encoding="utf-8", errors="replace")

errors = []
if f'set superusers="{superuser}"' not in text:
    errors.append("set superusers が grub.cfg に見つかりません")
if f"password_pbkdf2 {superuser} grub.pbkdf2.sha512." not in text:
    errors.append("password_pbkdf2 が grub.cfg に見つかりません")

menuentries = re.findall(r"^\s*menuentry\s+['\"]([^'\"]+)['\"]([^\n{]*)\{", text, re.MULTILINE)
if not menuentries:
    errors.append("menuentry が 1 件も検出できません")

normal_unrestricted = 0
recovery_unrestricted = 0
maint_protected = 0

for title, opts in menuentries:
    low_title = title.lower()
    has_unrestricted = "--unrestricted" in opts
    if "recovery" in low_title or "リカバリ" in title:
        if has_unrestricted:
            recovery_unrestricted += 1
    elif "cleangate maintenance" in low_title:
        if f"--users {superuser}" in opts and not has_unrestricted:
            maint_protected += 1
    elif has_unrestricted:
        normal_unrestricted += 1

if normal_unrestricted == 0:
    errors.append("通常起動エントリーに --unrestricted が付与されていません（無人起動が止まる恐れ）")
if recovery_unrestricted > 0:
    errors.append(f"リカバリーモードに --unrestricted が誤付与されています ({recovery_unrestricted}件)")
if maint_protected == 0:
    errors.append("認証付き保守コンソール非常口エントリーが見つかりません")

if errors:
    for e in errors:
        print(f"[VERIFY ERROR] {e}", file=sys.stderr)
    sys.exit(1)

print(
    f"GRUB_VERIFY_OK normal_unrestricted={normal_unrestricted} "
    f"recovery_unrestricted={recovery_unrestricted} maint_protected={maint_protected}"
)
PYEOF
}

write_maintenance_grub_entry() {
  local tmp_41
  tmp_41="$(mktemp)"
  # update-grub 実行のたびに最新カーネル・/etc/default/grub の GRUB_CMDLINE_LINUX・実パーティション情報を動的解決する
  cat > "$tmp_41" <<EOF
#!/usr/bin/env bash
# AI CleanGate: GRUB2 認証必須 保守コンソール非常口（動的生成・カーネル更新追従）
set -eu

SUPERUSER="${SUPERUSER}"

GRUB_CMDLINE_LINUX=""
if [ -r /etc/default/grub ]; then
  set +u
  # shellcheck disable=SC1091
  . /etc/default/grub >/dev/null 2>&1 || true
  set -u
fi

BOOT_UUID=""
BOOT_PREFIX=""
if [ "\$(findmnt -no TARGET /boot 2>/dev/null || true)" = "/boot" ]; then
  BOOT_UUID="\$(findmnt -no UUID /boot 2>/dev/null || true)"
  BOOT_PREFIX=""
else
  BOOT_UUID="\$(findmnt -no UUID / 2>/dev/null || true)"
  BOOT_PREFIX="/boot"
fi

ROOT_SOURCE="\$(findmnt -no SOURCE / 2>/dev/null || true)"
if [ -z "\$ROOT_SOURCE" ]; then
  exit 0
fi

# 最新カーネルを解決（/boot/vmlinuz-* の最新バージョン優先、フォールバックで uname -r）
KVER=""
for cand in \$(ls -1v /boot/vmlinuz-* 2>/dev/null | tac || true); do
  ver="\${cand#/boot/vmlinuz-}"
  if [ -f "/boot/initrd.img-\${ver}" ]; then
    KVER="\$ver"
    break
  fi
done
if [ -z "\$KVER" ]; then
  KVER="\$(uname -r)"
fi

VMLINUZ_PATH="\${BOOT_PREFIX}/vmlinuz-\${KVER}"
INITRD_PATH="\${BOOT_PREFIX}/initrd.img-\${KVER}"
if [ ! -f "/boot/vmlinuz-\${KVER}" ] || [ ! -f "/boot/initrd.img-\${KVER}" ]; then
  exit 0
fi

# grub-probe 経由で正規 GRUB モジュール名（part_gpt / part_msdos / part_bsd / ext2 等）を動的取得
PARTMAP_LINES=""
FS_LINES=""
if command -v grub-probe >/dev/null 2>&1; then
  for pm in \$(grub-probe --target=partmap /boot 2>/dev/null || true); do
    case "\$pm" in
      netbsd|openbsd) PARTMAP_LINES="\${PARTMAP_LINES}    insmod part_bsd\n" ;;
      part_*) PARTMAP_LINES="\${PARTMAP_LINES}    insmod \${pm}\n" ;;
      ?*) PARTMAP_LINES="\${PARTMAP_LINES}    insmod part_\${pm}\n" ;;
    esac
  done
  for fm in \$(grub-probe --target=fs /boot 2>/dev/null || true); do
    [ -n "\$fm" ] && FS_LINES="\${FS_LINES}    insmod \${fm}\n"
  done
fi
[ -z "\$PARTMAP_LINES" ] && PARTMAP_LINES="    insmod part_gpt\n"
[ -z "\$FS_LINES" ] && FS_LINES="    insmod ext2\n"

printf "menuentry 'AI CleanGate Maintenance Console (%s)' --users %s --class ubuntu --class gnu-linux {\n" "\${SUPERUSER}" "\${SUPERUSER}"
echo "    recordfail"
echo "    load_video"
echo "    insmod gzio"
printf "%b" "\${PARTMAP_LINES}"
printf "%b" "\${FS_LINES}"
if [ -n "\$BOOT_UUID" ]; then
  echo "    search --no-floppy --fs-uuid --set=root \${BOOT_UUID}"
fi
echo "    linux \${VMLINUZ_PATH} root=\${ROOT_SOURCE} ro \${GRUB_CMDLINE_LINUX} systemd.unit=multi-user.target"
echo "    initrd \${INITRD_PATH}"
echo "}"
EOF
  install -o root -g root -m 0755 "$tmp_41" "$GRUB_41_MAINT"
  rm -f "$tmp_41"
}

rollback_grub_files() {
  echo "[ROLLBACK] 初期バックアップから GRUB2 設定を復元しています..." >&2
  [ -f "$BACKUP_DIR/grub-40_custom.orig" ] && cp -p "$BACKUP_DIR/grub-40_custom.orig" "$GRUB_40"
  [ -f "$BACKUP_DIR/grub-10_linux.orig" ] && cp -p "$BACKUP_DIR/grub-10_linux.orig" "$GRUB_10"
  rm -f "$GRUB_41_MAINT"
  update-grub || true
}

obtain_pbkdf2_hash() {
  local raw=""
  if [ -n "$HASH_FILE" ]; then
    if [ ! -f "$HASH_FILE" ]; then
      echo "[ERROR] --hash-file が見つかりません: $HASH_FILE" >&2
      exit 1
    fi
    raw="$(grep -oE 'grub\.pbkdf2\.sha512\.[0-9]+\.[0-9A-Fa-f]+\.[0-9A-Fa-f]+' "$HASH_FILE" | head -n 1 || true)"
  else
    if ! command -v grub-mkpasswd-pbkdf2 >/dev/null 2>&1; then
      echo "[ERROR] grub-mkpasswd-pbkdf2 コマンドが見つかりません。" >&2
      exit 1
    fi
    echo "========================================================================" >&2
    echo "[必須] GRUB2 ブートローダ管理者 ($SUPERUSER) のパスワードを設定します。" >&2
    echo "       設定したパスワードはオフライン金庫等で厳重保管してください。" >&2
    echo "========================================================================" >&2
    local pw1="" pw2="" out=""
    if [ ! -r /dev/tty ] || [ ! -w /dev/tty ]; then
      echo "[ERROR] 対話端末 (/dev/tty) が利用できません。非対話実行時は --hash-file を指定してください。" >&2
      exit 1
    fi
    while true; do
      printf 'GRUB2 管理者 (%s) パスワードを入力してください: ' "$SUPERUSER" >/dev/tty
      read -r -s pw1 </dev/tty
      printf '\n' >/dev/tty
      if [ -z "$pw1" ]; then
        printf '[WARN] パスワードは空にできません。もう一度入力してください。\n' >/dev/tty
        continue
      fi
      printf '確認のためもう一度入力してください: ' >/dev/tty
      read -r -s pw2 </dev/tty
      printf '\n' >/dev/tty
      if [ "$pw1" != "$pw2" ]; then
        printf '[WARN] パスワードが一致しません。もう一度入力してください。\n' >/dev/tty
        continue
      fi
      break
    done
    out="$(printf '%s\n%s\n' "$pw1" "$pw2" | LC_ALL=C grub-mkpasswd-pbkdf2 2>/dev/null || true)"
    unset pw1 pw2
    raw="$(printf '%s\n' "$out" | grep -oE 'grub\.pbkdf2\.sha512\.[0-9]+\.[0-9A-Fa-f]+\.[0-9A-Fa-f]+' | head -n 1 || true)"
  fi

  if [ -z "$raw" ]; then
    echo "[ERROR] 有効な PBKDF2-SHA512 ハッシュを取得できませんでした。" >&2
    exit 1
  fi
  printf '%s' "$raw"
}

cmd_enable() {
  require_root
  if ! [[ "$SUPERUSER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
    echo "[ERROR] --superuser の形式が不正です: $SUPERUSER" >&2
    exit 1
  fi
  for f in "$GRUB_40" "$GRUB_10"; do
    if [ ! -f "$f" ]; then
      echo "[ERROR] GRUB 設定ファイルが見つかりません: $f" >&2
      exit 1
    fi
  done

  install -d -o root -g root -m 0700 "$BACKUP_DIR"
  [ ! -f "$BACKUP_DIR/grub-40_custom.orig" ] && cp -p "$GRUB_40" "$BACKUP_DIR/grub-40_custom.orig"
  [ ! -f "$BACKUP_DIR/grub-10_linux.orig" ] && cp -p "$GRUB_10" "$BACKUP_DIR/grub-10_linux.orig"

  local pbkdf2_hash
  pbkdf2_hash="$(obtain_pbkdf2_hash)"

  echo "[1/4] $GRUB_40 へ PBKDF2 認証設定を追記しています（0700 保護）..."
  local tmp_40
  tmp_40="$(mktemp)"
  python3 - "$GRUB_40" "$tmp_40" "$MARKER_BEGIN" "$MARKER_END" "$SUPERUSER" "$pbkdf2_hash" <<'PYEOF'
from pathlib import Path
import sys

src, dst, m_begin, m_end, superuser, pbkdf2 = sys.argv[1:7]
lines = Path(src).read_text(encoding="utf-8", errors="replace").splitlines()
out = []
skip = False
for line in lines:
    if line.strip() == m_begin:
        skip = True
        continue
    if line.strip() == m_end:
        skip = False
        continue
    if not skip:
        out.append(line)

out.extend([
    m_begin,
    f'set superusers="{superuser}"',
    f"password_pbkdf2 {superuser} {pbkdf2}",
    m_end,
])
Path(dst).write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
PYEOF
  install -o root -g root -m 0700 "$tmp_40" "$GRUB_40"
  rm -f "$tmp_40"

  echo "[2/4] $GRUB_10 の通常起動エントリーのみへ --unrestricted を付与しています..."
  if ! patch_10_linux_unrestricted "$GRUB_10"; then
    rollback_grub_files
    exit 1
  fi

  echo "[3/4] 動的解決型の認証付き保守コンソール非常口 ($GRUB_41_MAINT) を配置しています..."
  write_maintenance_grub_entry

  echo "[4/4] update-grub を実行し、生成された $GRUB_CFG (0600 保護) を自動検証しています..."
  if ! update-grub; then
    rollback_grub_files
    exit 1
  fi
  chmod 0600 "$GRUB_CFG" 2>/dev/null || true
  if ! verify_generated_grub_cfg "$GRUB_CFG" "$SUPERUSER"; then
    rollback_grub_files
    exit 1
  fi

  echo ""
  echo "[完了] GRUB2 ブートローダ保護を適用しました。"
  echo "  - 通常起動: 無認証で無人起動可能 (--unrestricted)"
  echo "  - e / c / リカバリーモード / 保守非常口: GRUB 管理者 ($SUPERUSER) 認証必須"
}

cmd_disable() {
  require_root
  rollback_grub_files
  echo "[完了] GRUB2 ブートローダ保護を解除し、初期状態へ復元しました。"
}

cmd_status() {
  echo "=== AI CleanGate GRUB2 保護ステータス ==="
  if [ -f "$GRUB_40" ]; then
    printf "  40_custom 権限       : %s\n" "$(stat -c '%U:%G %a' "$GRUB_40")"
    grep -q 'password_pbkdf2' "$GRUB_40" && echo "  40_custom PBKDF2     : 設定済み" || echo "  40_custom PBKDF2     : 未設定"
  fi
  printf "  保守非常口 (41_maint): %s\n" "$([ -x "$GRUB_41_MAINT" ] && echo "配置済み" || echo "未配置")"
  if [ -r "$GRUB_CFG" ]; then
    printf "  grub.cfg 権限        : %s\n" "$(stat -c '%U:%G %a' "$GRUB_CFG")"
    if verify_generated_grub_cfg "$GRUB_CFG" "$SUPERUSER" >/dev/null 2>&1; then
      echo "  grub.cfg 整合検証    : PASS"
    else
      echo "  grub.cfg 整合検証    : 未適用または不整合（sudo 実行で詳細確認可）"
    fi
  else
    echo "  grub.cfg 整合検証    : 読取権限なし（sudo で実行してください）"
  fi
}

SUBCMD="${1:-}"
shift || true

while [ $# -gt 0 ]; do
  case "$1" in
    --superuser) SUPERUSER="${2:-}"; shift 2 ;;
    --hash-file) HASH_FILE="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] 不明なオプション: $1" >&2; usage; exit 1 ;;
  esac
done

case "$SUBCMD" in
  enable) cmd_enable ;;
  disable) cmd_disable ;;
  status) cmd_status ;;
  -h|--help|help|"") usage ;;
  *) echo "[ERROR] 不明なサブコマンド: $SUBCMD" >&2; usage; exit 1 ;;
esac

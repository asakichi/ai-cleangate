#!/usr/bin/env bash
# AI CleanGate 評価機・本番機（Ubuntu）用：ホワイトリスト配布アーカイブからのインストール・更新・テスト・タッチパッド反映スクリプト
# Usage:
#   通常更新: bash ~/ai-cleangate/cleangate-install.sh
#   初回移行: bash /run/media/$USER/<USB名>/UPDATE/cleangate-install.sh
#   明示指定: bash ~/ai-cleangate/cleangate-install.sh /path/to/cleangate-release.tar.gz
#   オプション:
#     --with-custom-categories     カスタム辞書カテゴリ機能を有効化して配置する
#     --without-custom-categories  カスタム辞書カテゴリ機能を無効化する（既存設定を削除）

set -euo pipefail

ORIG_ARGS=("$@")
EXPLICIT_ARCHIVE_ARG=0
APP_DIR=""
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ARCHIVE_NAME="cleangate-release.tar.gz"
ARCHIVE_PATH=""
CUSTOM_CATEGORIES_MODE="keep"
CUSTOM_CATEGORIES_STATUS="無効（デフォルト・未配置）"
KIOSK_MODE=0
STAGE_DIR=""
TMP_TEST_DATA=""
REEXEC_SCRIPT=""
REEXEC_ACTIVE="${CLEANGATE_INSTALL_REEXEC:-0}"
REEXEC_SELF_CLEANUP="${CLEANGATE_INSTALL_SELF_CLEANUP:-}"
unset CLEANGATE_INSTALL_REEXEC CLEANGATE_INSTALL_SELF_CLEANUP

cleanup_temp_dirs() {
  if [ -n "${STAGE_DIR:-}" ] && [ -d "$STAGE_DIR" ]; then
    rm -rf "$STAGE_DIR"
  fi
  if [ -n "${TMP_TEST_DATA:-}" ] && [ -d "$TMP_TEST_DATA" ]; then
    rm -rf "$TMP_TEST_DATA"
  fi
  if [ -n "${REEXEC_SCRIPT:-}" ] && [ -f "$REEXEC_SCRIPT" ] && [ ! -L "$REEXEC_SCRIPT" ]; then
    rm -f "$REEXEC_SCRIPT"
  fi
  if [ "$REEXEC_ACTIVE" = "1" ] && [ -n "$REEXEC_SELF_CLEANUP" ]; then
    local expected_tmp_dir cleanup_dir cleanup_base
    expected_tmp_dir="${TMPDIR:-/tmp}"
    expected_tmp_dir="${expected_tmp_dir%/}"
    [ -z "$expected_tmp_dir" ] && expected_tmp_dir="/"
    cleanup_dir="$(dirname "$REEXEC_SELF_CLEANUP")"
    cleanup_base="$(basename "$REEXEC_SELF_CLEANUP")"
    if [ "$cleanup_dir" = "$expected_tmp_dir" ] && [ "$REEXEC_SELF_CLEANUP" = "$0" ] \
       && [ -f "$REEXEC_SELF_CLEANUP" ] && [ ! -L "$REEXEC_SELF_CLEANUP" ]; then
      case "$cleanup_base" in
        cleangate-install-reexec.??????.sh)
          rm -f "$REEXEC_SELF_CLEANUP"
          ;;
      esac
    fi
  fi
}
trap 'cleanup_temp_dirs' EXIT

show_usage() {
  cat <<'EOF'
AI CleanGate インストール・更新スクリプト (cleangate-install.sh)

使い方:
  bash cleangate-install.sh [オプション] [/path/to/cleangate-release.tar.gz]

選択できるオプション:
  --app-dir <path>             インストール先アプリディレクトリを明示指定
                               （省略時: root 実行かつ /opt/ai-cleangate 存在時は /opt/ai-cleangate、
                                それ以外は $HOME/ai-cleangate）
  --with-custom-categories     カスタム辞書カテゴリ機能を有効化してインストールする
                               （config/.custom_dict_categories を配置）
  --without-custom-categories  カスタム辞書カテゴリ機能を無効化する
                               （既存の config/.custom_dict_categories を削除）
  -h, --help                   このヘルプ（選択できるオプション一覧）を表示して終了

既定の動作（オプションなし）:
  - アーカイブ省略時は、同ディレクトリまたは接続中 USB の UPDATE/cleangate-release.tar.gz を自動検出します。
  - カスタム辞書カテゴリ機能は新規配置しません（すでに配置済みの契約端末では既存設定を保持します）。

実行例:
  通常更新（デフォルト・custom-categories なし）:
    bash ~/ai-cleangate/cleangate-install.sh
  custom-categories を有効にしてインストール:
    bash ~/ai-cleangate/cleangate-install.sh --with-custom-categories
  custom-categories を無効化して更新:
    bash ~/ai-cleangate/cleangate-install.sh --without-custom-categories
  アーカイブを指定してインストール:
    bash ~/ai-cleangate/cleangate-install.sh --with-custom-categories /run/media/$USER/<USB名>/UPDATE/cleangate-release.tar.gz
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --app-dir)
      APP_DIR="${2:-}"
      shift 2
      ;;
    --with-custom-categories)
      CUSTOM_CATEGORIES_MODE="enable"
      shift
      ;;
    --without-custom-categories)
      CUSTOM_CATEGORIES_MODE="disable"
      shift
      ;;
    -h|--help)
      show_usage
      exit 0
      ;;
    -*)
      echo "[ERROR] 不明なオプションです: $1（詳しくは --help を確認してください）" >&2
      exit 1
      ;;
    *)
      if [ -n "$ARCHIVE_PATH" ]; then
        echo "[ERROR] アーカイブパスは 1 つだけ指定してください: $1" >&2
        exit 1
      fi
      ARCHIVE_PATH="$1"
      EXPLICIT_ARCHIVE_ARG=1
      shift
      ;;
  esac
done

# インストール先ディレクトリの自動判定（キオスク配置 /opt/ai-cleangate と従来 $HOME/ai-cleangate の両対応）
if [ -z "$APP_DIR" ]; then
  if [ "$(id -u)" -eq 0 ] && [ -f "/opt/ai-cleangate/app.py" ]; then
    APP_DIR="/opt/ai-cleangate"
  else
    APP_DIR="$HOME/ai-cleangate"
  fi
fi
# 危険なルート／システム直下パスへの誤展開・rm -rf 防止（正規化後に検査）
if command -v realpath >/dev/null 2>&1; then
  APP_DIR="$(realpath -m "$APP_DIR" 2>/dev/null || echo "$APP_DIR")"
fi
while [[ "$APP_DIR" == */ && "$APP_DIR" != "/" ]]; do
  APP_DIR="${APP_DIR%/}"
done
case "$APP_DIR" in
  ""|"/"|"/bin"|"/boot"|"/dev"|"/etc"|"/home"|"/lib"|"/lib64"|"/opt"|"/proc"|"/root"|"/run"|"/sbin"|"/sys"|"/tmp"|"/usr"|"/var")
    echo "[ERROR] 安全のため不正な --app-dir は指定できません: ${APP_DIR:-/}" >&2
    exit 1
    ;;
esac
if [ "$APP_DIR" = "/opt/ai-cleangate" ] || [ -f /etc/systemd/system/cleangate-app.service ]; then
  if [ "$(id -u)" -eq 0 ] && [ "$APP_DIR" = "/opt/ai-cleangate" ]; then
    KIOSK_MODE=1
  fi
fi

# 1. 配布アーカイブの検出（引数 → 同ディレクトリ → USB 自動探索）
if [ -n "$ARCHIVE_PATH" ]; then
  if [ ! -f "$ARCHIVE_PATH" ]; then
    echo "[ERROR] 指定されたアーカイブが見つかりません: $ARCHIVE_PATH" >&2
    exit 1
  fi
elif [ -f "$SCRIPT_DIR/$ARCHIVE_NAME" ]; then
  ARCHIVE_PATH="$SCRIPT_DIR/$ARCHIVE_NAME"
else
  for base in "/run/cleangate-usb" "/run/media/${SUDO_USER:-${USER:-root}}" "/media/${SUDO_USER:-${USER:-root}}" "/run/media/${USER:-root}" "/media/${USER:-root}"; do
    if [ -d "$base" ]; then
      found=$(find "$base" -maxdepth 3 -type f -name "$ARCHIVE_NAME" 2>/dev/null | head -n 1 || true)
      if [ -n "$found" ]; then
        ARCHIVE_PATH="$found"
        break
      fi
    fi
  done
fi

if [ -z "$ARCHIVE_PATH" ]; then
  echo "[ERROR] USB 内に UPDATE/$ARCHIVE_NAME が見つかりません。" >&2
  echo "Windows 開発機で .\\cleangate-bundle.bat を実行し、USB を挿入した状態でもう一度実行してください。" >&2
  exit 1
fi

ARCHIVE_DIR="$(cd "$(dirname "$ARCHIVE_PATH")" && pwd)"
ARCHIVE_BASE="$(basename "$ARCHIVE_PATH")"
SHA_PATH="$ARCHIVE_DIR/$ARCHIVE_BASE.sha256"

echo "[1/5] 配布アーカイブを検出しました: $ARCHIVE_PATH"
if [ -f "$SHA_PATH" ]; then
  echo "      SHA-256 整合性を検証しています..."
  (cd "$ARCHIVE_DIR" && sha256sum -c "$ARCHIVE_BASE.sha256")
else
  echo "[WARN] $SHA_PATH が見つからないため SHA-256 検証をスキップします。"
fi

# 2. 一時ディレクトリへ展開
STAGE_DIR="$(mktemp -d)"

echo "[2/5] アーカイブを展開しています..."
tar -xzf "$ARCHIVE_PATH" -C "$STAGE_DIR"

if [ ! -f "$STAGE_DIR/app.py" ] || [ ! -d "$STAGE_DIR/src" ]; then
  echo "[ERROR] アーカイブ内容が不正です（app.py または src/ が見つかりません）。" >&2
  exit 1
fi

# 自己更新時の新版配備漏れ防止:
# アーカイブ内の cleangate-install.sh が実行中スクリプトと異なる場合、
# 新版で追加された /usr/local/sbin/* 配備処理等を初回から適用するため 1 回だけ新版へ引き継ぐ
if [ "$REEXEC_ACTIVE" != "1" ] && [ -f "$STAGE_DIR/cleangate-install.sh" ] && [ ! -L "$STAGE_DIR/cleangate-install.sh" ]; then
  SELF_SCRIPT_PATH="$(readlink -f "$0" 2>/dev/null || echo "$0")"
  SELF_HASH=""
  NEW_HASH=""
  if [ -f "$SELF_SCRIPT_PATH" ] && command -v sha256sum >/dev/null 2>&1; then
    SELF_HASH="$(sha256sum "$SELF_SCRIPT_PATH" | awk '{print $1}')"
    NEW_HASH="$(sha256sum "$STAGE_DIR/cleangate-install.sh" | awk '{print $1}')"
  fi
  if [ -n "$SELF_HASH" ] && [ -n "$NEW_HASH" ] && [ "$SELF_HASH" != "$NEW_HASH" ]; then
    if bash -n "$STAGE_DIR/cleangate-install.sh" >/dev/null 2>&1; then
      REEXEC_SCRIPT="$(mktemp "${TMPDIR:-/tmp}/cleangate-install-reexec.XXXXXX.sh")"
      chmod 0700 "$REEXEC_SCRIPT"
      cat "$STAGE_DIR/cleangate-install.sh" > "$REEXEC_SCRIPT"
      rm -rf "$STAGE_DIR"
      STAGE_DIR=""
      REEXEC_ARGS=()
      if [ "${#ORIG_ARGS[@]}" -gt 0 ]; then
        REEXEC_ARGS=("${ORIG_ARGS[@]}")
      fi
      if [ "$EXPLICIT_ARCHIVE_ARG" -eq 0 ]; then
        REEXEC_ARGS+=("$ARCHIVE_DIR/$ARCHIVE_BASE")
      fi
      echo "      新版 cleangate-install.sh を検出したため、新版プロセスへ切り替えて続行します..."
      exec env CLEANGATE_INSTALL_REEXEC=1 CLEANGATE_INSTALL_SELF_CLEANUP="$REEXEC_SCRIPT" bash "$REEXEC_SCRIPT" "${REEXEC_ARGS[@]}"
    else
      echo "[WARN] アーカイブ内 cleangate-install.sh の構文検証に失敗したため、現行スクリプトのまま続行します。" >&2
    fi
  fi
fi

# タッチパッド関連スクリプトの更新有無を判定するため反映前のハッシュを記録
_hash_touchpad() {
  local f1="$APP_DIR/scripts/fix-touchpad-permanently.sh"
  local f2="$APP_DIR/scripts/reload-touchpad.service"
  {
    [ -f "$f1" ] && sha256sum "$f1" || echo "none1"
    [ -f "$f2" ] && sha256sum "$f2" || echo "none2"
  } 2>/dev/null
}
BEFORE_TP_HASH="$(_hash_touchpad)"

# オフライン時刻校正ヘルパー関連スクリプトの更新有無を判定するため反映前のハッシュを記録
_hash_clock_helper() {
  local f1="$APP_DIR/scripts/cleangate-set-time.sh"
  local f2="$APP_DIR/scripts/setup-clock-helper.sh"
  {
    [ -f "$f1" ] && sha256sum "$f1" || echo "none_clk1"
    [ -f "$f2" ] && sha256sum "$f2" || echo "none_clk2"
  } 2>/dev/null
}
BEFORE_CLK_HASH="$(_hash_clock_helper)"

# Firefox ポリシー設定スクリプトの更新有無を判定するため反映前のハッシュを記録
_hash_firefox_policy() {
  local f1="$APP_DIR/scripts/setup-firefox-policy.sh"
  {
    [ -f "$f1" ] && sha256sum "$f1" || echo "none_ff1"
  } 2>/dev/null
}
BEFORE_FF_HASH="$(_hash_firefox_policy)"

echo "[3/5] 最新コードを $APP_DIR へクリーン反映しています（.venv・DATA・既存辞書・保持ポリシー設定は保持）..."
mkdir -p "$APP_DIR" "$APP_DIR/config" "$APP_DIR/.streamlit"

# コード・スクリプト・テスト・ブランド資産領域は旧不要ファイルが残らないようクリーン同期
for dir_name in src scripts tests assets; do
  if [ -d "$STAGE_DIR/$dir_name" ]; then
    rm -rf "$APP_DIR/$dir_name"
    cp -r "$STAGE_DIR/$dir_name" "$APP_DIR/$dir_name"
  fi
done

# 単体ファイル反映（cleangate-install.sh 自身は新 inode 置換し実行中スクリプトの上書き破損を防止）
for file_name in app.py pyproject.toml requirements.txt .streamlit/config.toml; do
  if [ -f "$STAGE_DIR/$file_name" ]; then
    cp "$STAGE_DIR/$file_name" "$APP_DIR/$file_name"
  fi
done
if [ -f "$STAGE_DIR/cleangate-install.sh" ]; then
  install -m 0755 "$STAGE_DIR/cleangate-install.sh" "$APP_DIR/cleangate-install.sh"
fi

# オフライン時刻防衛のリリース下限チェック用に RELEASE_INFO.txt のローカル控えを保持
if [ -f "$ARCHIVE_DIR/RELEASE_INFO.txt" ] && [ ! "$ARCHIVE_DIR/RELEASE_INFO.txt" -ef "$APP_DIR/RELEASE_INFO.txt" ]; then
  cp "$ARCHIVE_DIR/RELEASE_INFO.txt" "$APP_DIR/RELEASE_INFO.txt"
fi

# 地元辞書は環境ごとのカスタマイズを消さないよう既存優先で保護
if [ -f "$STAGE_DIR/config/local_dictionary.json" ]; then
  if [ -f "$APP_DIR/config/local_dictionary.json" ]; then
    echo "      既存の $APP_DIR/config/local_dictionary.json を保持しました（上書きスキップ）。"
  else
    cp "$STAGE_DIR/config/local_dictionary.json" "$APP_DIR/config/local_dictionary.json"
    echo "      初期辞書 $APP_DIR/config/local_dictionary.json を配置しました。"
  fi
fi

# プラン別保持ポリシー設定は納品時の契約設定を消さないよう既存優先で保護
if [ -f "$STAGE_DIR/config/plan_policy.json" ]; then
  if [ -f "$APP_DIR/config/plan_policy.json" ]; then
    echo "      既存の $APP_DIR/config/plan_policy.json を保持しました（上書きスキップ）。"
  else
    cp "$STAGE_DIR/config/plan_policy.json" "$APP_DIR/config/plan_policy.json"
    echo "      初期保持ポリシー $APP_DIR/config/plan_policy.json を配置しました。"
  fi
fi

# カスタム辞書カテゴリ設定（オプション：デフォルト新規配置なし・契約端末の既存設定は更新時保持）
CUSTOM_CAT_SRC="$STAGE_DIR/config/.custom_dict_categories"
CUSTOM_CAT_DST="$APP_DIR/config/.custom_dict_categories"
if [ "$CUSTOM_CATEGORIES_MODE" = "enable" ]; then
  if [ -f "$CUSTOM_CAT_SRC" ]; then
    if [ -f "$CUSTOM_CAT_DST" ]; then
      cp "$CUSTOM_CAT_SRC" "$CUSTOM_CAT_DST"
      CUSTOM_CATEGORIES_STATUS="有効化しました（config/.custom_dict_categories を更新配置）"
    else
      cp "$CUSTOM_CAT_SRC" "$CUSTOM_CAT_DST"
      CUSTOM_CATEGORIES_STATUS="有効化しました（config/.custom_dict_categories を新規配置）"
    fi
    echo "      custom-categories: $CUSTOM_CATEGORIES_STATUS"
  else
    echo "[ERROR] アーカイブ内に config/.custom_dict_categories が見つかりません。" >&2
    exit 1
  fi
elif [ "$CUSTOM_CATEGORIES_MODE" = "disable" ]; then
  if [ -f "$CUSTOM_CAT_DST" ]; then
    rm -f "$CUSTOM_CAT_DST"
    CUSTOM_CATEGORIES_STATUS="無効化しました（既存の config/.custom_dict_categories を削除）"
  else
    CUSTOM_CATEGORIES_STATUS="無効のままです（config/.custom_dict_categories は未配置）"
  fi
  echo "      custom-categories: $CUSTOM_CATEGORIES_STATUS"
else
  if [ -f "$CUSTOM_CAT_DST" ]; then
    CUSTOM_CATEGORIES_STATUS="有効（既存の config/.custom_dict_categories を保持）"
    echo "      custom-categories: $CUSTOM_CATEGORIES_STATUS"
  else
    CUSTOM_CATEGORIES_STATUS="無効（デフォルト・未配置）"
  fi
fi

# 念のためスクリプト類の改行コード・実行権限を整える
if command -v dos2unix >/dev/null 2>&1; then
  dos2unix "$APP_DIR/cleangate-install.sh" "$APP_DIR/scripts/"*.sh "$APP_DIR/scripts/kiosk/"*.sh "$APP_DIR/scripts/kiosk/"*.py >/dev/null 2>&1 || true
fi
chmod +x "$APP_DIR/cleangate-install.sh" "$APP_DIR/scripts/"*.sh "$APP_DIR/scripts/kiosk/"*.sh "$APP_DIR/scripts/kiosk/"*.py 2>/dev/null || true

# キオスク配置 (/opt/ai-cleangate) 時は root:root RO 所有権と全ファイル読取権限を維持
if [ "$KIOSK_MODE" -eq 1 ]; then
  chown -R root:root "$APP_DIR"
  chmod -R a+rX,go-w "$APP_DIR"
  chmod 0755 "$APP_DIR"
  find "$APP_DIR/scripts" -type f \( -name "*.sh" -o -name "*.py" \) -exec chmod 0755 {} + 2>/dev/null || true
  chmod 0755 "$APP_DIR/cleangate-install.sh" 2>/dev/null || true
fi

AFTER_TP_HASH="$(_hash_touchpad)"
TOUCHPAD_UPDATED=0
if [ "$BEFORE_TP_HASH" != "$AFTER_TP_HASH" ] || [ ! -x /usr/local/sbin/reload-touchpad ]; then
  TOUCHPAD_UPDATED=1
fi

AFTER_CLK_HASH="$(_hash_clock_helper)"
CLOCK_HELPER_UPDATED=0
if [ "$KIOSK_MODE" -eq 0 ]; then
  if [ "$BEFORE_CLK_HASH" != "$AFTER_CLK_HASH" ] || [ ! -x /usr/local/sbin/cleangate-set-time ] || ! sudo -n -l /usr/local/sbin/cleangate-set-time >/dev/null 2>&1; then
    CLOCK_HELPER_UPDATED=1
  fi
fi

AFTER_FF_HASH="$(_hash_firefox_policy)"
FIREFOX_POLICY_UPDATED=0
if [ "$KIOSK_MODE" -eq 0 ]; then
  if [ "$BEFORE_FF_HASH" != "$AFTER_FF_HASH" ] || [ ! -f /etc/firefox/policies/policies.json ]; then
    FIREFOX_POLICY_UPDATED=1
  fi
fi

# デスクトップアイコン・ランチャーが設置済みなら最新へ同期（通常デスクトップ構成のみ）
if [ "$KIOSK_MODE" -eq 0 ] && [ -d "$HOME/.local/share/applications" ] && [ -f "$APP_DIR/scripts/install-desktop-shortcuts.sh" ]; then
  bash "$APP_DIR/scripts/install-desktop-shortcuts.sh" >/dev/null 2>&1 || true
fi

echo "[4/5] 起動中の AI CleanGate (Streamlit) を安全に停止しています..."
if [ "$KIOSK_MODE" -eq 1 ] && systemctl list-unit-files cleangate-app.service --no-legend 2>/dev/null | grep -q .; then
  systemctl stop cleangate-app.service 2>/dev/null || true
  # キオスク関連システムコマンド・特権ヘルパー・systemd ユニット定義を最新へ同期
  local_units_updated=0
  if [ -f "$APP_DIR/scripts/kiosk/cleangate-app.service" ] && [ -f /etc/systemd/system/cleangate-app.service ]; then
    install -o root -g root -m 0644 "$APP_DIR/scripts/kiosk/cleangate-app.service" /etc/systemd/system/cleangate-app.service
    local_units_updated=1
  fi
  if [ -f "$APP_DIR/scripts/kiosk/cleangate-privd.service" ] && [ -f /etc/systemd/system/cleangate-privd.service ]; then
    install -o root -g root -m 0644 "$APP_DIR/scripts/kiosk/cleangate-privd.service" /etc/systemd/system/cleangate-privd.service
    local_units_updated=1
  fi
  if [ "$local_units_updated" -eq 1 ]; then
    systemctl daemon-reload
  fi
  if [ -f "$APP_DIR/scripts/kiosk/cleangate-privd.py" ] && [ -d /usr/local/libexec/cleangate-privd ]; then
    install -o root -g root -m 0755 "$APP_DIR/scripts/kiosk/cleangate-privd.py" /usr/local/libexec/cleangate-privd/cleangate-privd.py
    systemctl restart cleangate-privd.service 2>/dev/null || true
  fi
  if [ -f "$APP_DIR/scripts/cleangate-set-time.sh" ] && [ -f /usr/local/sbin/cleangate-set-time ]; then
    install -o root -g root -m 0755 "$APP_DIR/scripts/cleangate-set-time.sh" /usr/local/sbin/cleangate-set-time
  fi
  if [ -f "$APP_DIR/scripts/kiosk/cleangate-usbguard.sh" ] && [ -f /usr/local/sbin/cleangate-usbguard ]; then
    install -o root -g root -m 0755 "$APP_DIR/scripts/kiosk/cleangate-usbguard.sh" /usr/local/sbin/cleangate-usbguard
  fi
  if [ -f "$APP_DIR/scripts/kiosk/cleangate-usb.sh" ]; then
    install -o root -g root -m 0755 "$APP_DIR/scripts/kiosk/cleangate-usb.sh" /usr/local/sbin/cleangate-usb
  fi
  # 旧名称 cleangate-sysusb の残骸掃除（一時許可 state ファイルがあれば新パスへ無停止移行）
  if [ -f /run/cleangate-sysusb.state ] && [ ! -f /run/cleangate-usb.state ]; then
    mv -f /run/cleangate-sysusb.state /run/cleangate-usb.state 2>/dev/null || true
    chmod 0600 /run/cleangate-usb.state 2>/dev/null || true
  fi
  rm -f /usr/local/sbin/cleangate-sysusb "$APP_DIR/scripts/kiosk/cleangate-sysusb.sh"
  if [ -f "$APP_DIR/scripts/kiosk/test-kiosk-ime.sh" ]; then
    install -o root -g root -m 0755 "$APP_DIR/scripts/kiosk/test-kiosk-ime.sh" /usr/local/sbin/cleangate-ime-test
  fi
  if [ -f "$APP_DIR/scripts/cleangate-airgap.sh" ] && [ -f /usr/local/sbin/cleangate-airgap ]; then
    install -o root -g root -m 0755 "$APP_DIR/scripts/cleangate-airgap.sh" /usr/local/sbin/cleangate-airgap
  fi
  if [ -f "$APP_DIR/scripts/kiosk/setup-chrome-policy.sh" ] && [ -f /etc/opt/chrome/policies/managed/cleangate-kiosk.json ]; then
    echo "      Chrome マネージドポリシーを最新へ同期しています..."
    bash "$APP_DIR/scripts/kiosk/setup-chrome-policy.sh" enable
  fi
  if [ -f "$APP_DIR/scripts/kiosk/setup-gnome-kiosk.sh" ] && [ -f /usr/local/libexec/cleangate-kiosk/session.sh ]; then
    echo "      キオスクセッション定義・専用 dconf ロックを最新へ同期しています..."
    if [ -f /etc/gdm3/custom.conf ] && grep -Eq '^\s*AutomaticLoginEnable\s*=\s*true\b' /etc/gdm3/custom.conf; then
      bash "$APP_DIR/scripts/kiosk/setup-gnome-kiosk.sh" enable
    else
      bash "$APP_DIR/scripts/kiosk/setup-gnome-kiosk.sh" enable --defer-autologin
    fi
  fi
  if [ -f "$APP_DIR/scripts/kiosk/setup-os-hardening.sh" ] && [ -f /etc/audit/rules.d/90-cleangate-kiosk.rules ]; then
    echo "      auditd 改ざん監視ルールを最新へ同期しています..."
    bash "$APP_DIR/scripts/kiosk/setup-os-hardening.sh" sync-audit
  fi
  if [ -f "$APP_DIR/scripts/kiosk/setup-usb-automount.sh" ] && [ -f /usr/local/sbin/cleangate-usb-mount ]; then
    echo "      セキュア USB 自動マウント設定を最新へ同期しています..."
    bash "$APP_DIR/scripts/kiosk/setup-usb-automount.sh" enable
  fi
else
  pkill -f "streamlit run.*app\.py" 2>/dev/null || true
fi

echo "[5/5] Python 依存パッケージ確認・ユニットテストを実行しています..."
if [ -x "$APP_DIR/.venv/bin/python" ]; then
  MISSING_DEPS="$("$APP_DIR/.venv/bin/python" - <<'PY'
import importlib.util
required = [
    ("streamlit", "streamlit"),
    ("pandas", "pandas"),
    ("presidio_analyzer", "presidio-analyzer"),
    ("presidio_anonymizer", "presidio-anonymizer"),
    ("spacy", "spacy"),
    ("docx", "python-docx"),
    ("openpyxl", "openpyxl"),
    ("pypdf", "pypdf"),
    ("cryptography", "cryptography"),
    ("pytest", "pytest"),
]
missing = [pkg for mod, pkg in required if importlib.util.find_spec(mod) is None]
print(" ".join(missing))
PY
)"
  if [ -n "$MISSING_DEPS" ]; then
    echo "" >&2
    echo "========================================================================" >&2
    echo "[ERROR] $APP_DIR/.venv に必須 Python パッケージが不足しています:" >&2
    echo "        不足パッケージ: $MISSING_DEPS" >&2
    echo "" >&2
    echo "  以下のいずれかの方法で .venv へ追加導入してから再実行してください:" >&2
    echo "  (A) オフライン wheel 搬入:" >&2
    echo "      $APP_DIR/.venv/bin/pip install --no-index --find-links=<USB>/wheels -r $APP_DIR/requirements.txt" >&2
    echo "  (B) 保守時一時オンライン接続:" >&2
    echo "      sudo cleangate-airgap off" >&2
    echo "      $APP_DIR/.venv/bin/pip install -r $APP_DIR/requirements.txt" >&2
    echo "      sudo cleangate-airgap on" >&2
    echo "========================================================================" >&2
    exit 1
  fi
  if [ "$KIOSK_MODE" -eq 1 ]; then
    TMP_TEST_DATA="$(mktemp -d)"
    if ! (cd "$APP_DIR" && CLEANGATE_DATA_DIR="$TMP_TEST_DATA" .venv/bin/python -m pytest -v); then
      rm -rf "$TMP_TEST_DATA"
      echo "[ERROR] ユニットテストに失敗したため cleangate-app.service は安全のため停止のまま中断します。" >&2
      exit 1
    fi
    rm -rf "$TMP_TEST_DATA"
    if systemctl list-unit-files cleangate-app.service --no-legend 2>/dev/null | grep -q .; then
      echo "      cleangate-app.service を再起動しています..."
      systemctl start cleangate-app.service
      app_ready=0
      for _ in $(seq 1 10); do
        if systemctl is-active --quiet cleangate-app.service; then
          app_ready=1
          break
        fi
        sleep 1
      done
      if [ "$app_ready" -ne 1 ]; then
        echo "[ERROR] cleangate-app.service の起動確認に失敗しました。journalctl -u cleangate-app.service -n 50 で確認してください。" >&2
        exit 1
      fi
    fi
  else
    (cd "$APP_DIR" && .venv/bin/python -m pytest -v)
  fi
else
  echo "[WARN] $APP_DIR/.venv が見つからないため依存確認・テストをスキップしました。"
fi

echo ""
echo "[完了] 最新コードへのインストール・更新が完了しました！"
if [ -f "$ARCHIVE_DIR/RELEASE_INFO.txt" ]; then
  grep -E "^(Version|Build No|Mode|Summary|SHA-256|Files)" "$ARCHIVE_DIR/RELEASE_INFO.txt" | sed 's/^/  /' || true
fi
echo "  Custom Categories : $CUSTOM_CATEGORIES_STATUS"

if [ -d "$HOME/ai-cleangate-repo" ]; then
  echo ""
  echo "[参考] 旧 git bundle 方式の $HOME/ai-cleangate-repo は新方式では不要になりました（必要に応じて手動削除できます）。"
fi

if [ "$TOUCHPAD_UPDATED" -eq 1 ]; then
  echo ""
  echo "========================================================================"
  echo "[重要] タッチパッド関連スクリプト（fix-touchpad-permanently.sh /"
  echo "       reload-touchpad.service）が更新（または未適用）されています。"
  echo "       システム側へ反映するため、必ず以下を実行してください："
  echo "         sudo bash $APP_DIR/scripts/fix-touchpad-permanently.sh"
  echo "========================================================================"
  if [ -t 0 ]; then
    read -r -p "今すぐ sudo bash $APP_DIR/scripts/fix-touchpad-permanently.sh を実行しますか？ [y/N]: " ans
    if [[ "$ans" =~ ^[yY]$ ]]; then
      sudo bash "$APP_DIR/scripts/fix-touchpad-permanently.sh"
    fi
  fi
else
  echo ""
  echo "[案内] fix-touchpad-permanently.sh / reload-touchpad.service を更新した場合は、"
  echo "       必ず以下を実行してシステム側へ反映してください："
  echo "         sudo bash $APP_DIR/scripts/fix-touchpad-permanently.sh"
fi
if [ "$CLOCK_HELPER_UPDATED" -eq 1 ]; then
  echo ""
  echo "========================================================================"
  echo "[重要] オフライン時刻校正ヘルパー（cleangate-set-time.sh /"
  echo "       setup-clock-helper.sh）が更新（または未適用）されています。"
  echo "       システム側へ反映するため、以下を実行してください："
  echo "         sudo bash ~/ai-cleangate/scripts/setup-clock-helper.sh"
  echo "========================================================================"
  if [ -t 0 ]; then
    read -r -p "今すぐ sudo bash ~/ai-cleangate/scripts/setup-clock-helper.sh を実行しますか？ [y/N]: " ans_clk
    if [[ "$ans_clk" =~ ^[yY]$ ]]; then
      sudo bash "$APP_DIR/scripts/setup-clock-helper.sh" "$USER"
    fi
  fi
fi
if [ "$FIREFOX_POLICY_UPDATED" -eq 1 ]; then
  echo ""
  echo "========================================================================"
  echo "[重要] Firefox ポリシー設定（パスワード自動生成・保存・履歴のロック無効化）"
  echo "       が更新（または未適用）されています。"
  echo "       システム側へ反映するため、以下を実行してください："
  echo "         sudo bash ~/ai-cleangate/scripts/setup-firefox-policy.sh"
  echo "========================================================================"
  if [ -t 0 ]; then
    read -r -p "今すぐ sudo bash ~/ai-cleangate/scripts/setup-firefox-policy.sh を実行しますか？ [y/N]: " ans_ff
    if [[ "$ans_ff" =~ ^[yY]$ ]]; then
      sudo bash "$APP_DIR/scripts/setup-firefox-policy.sh"
    fi
  fi
fi

echo ""
if [ "$KIOSK_MODE" -eq 1 ]; then
  echo "[キオスク保守完了案内] USB を抜く前に以下で安全解除し、正鍵 USB へ差し替えてキオスク稼働へ戻してください:"
  echo "       cd ~ && sudo cleangate-usb umount"
  echo "       sudo cleangate-exit-maintenance && sudo reboot"
else
  echo "[参考] 起動鍵 USB・自動ログイン設定は端末管理者が手動で管理します："
  echo "       sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh status"
  echo "       sudo bash ~/ai-cleangate/scripts/setup-kiosk-autologin.sh status \"\$USER\""
  echo ""
  echo "サイドバーの「AI CleanGate」アイコンをクリックして起動してください。"
fi

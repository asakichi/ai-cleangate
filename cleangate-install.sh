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

APP_DIR="$HOME/ai-cleangate"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ARCHIVE_NAME="cleangate-release.tar.gz"
ARCHIVE_PATH=""
CUSTOM_CATEGORIES_MODE="keep"
CUSTOM_CATEGORIES_STATUS="無効（デフォルト・未配置）"

show_usage() {
  cat <<'EOF'
AI CleanGate インストール・更新スクリプト (cleangate-install.sh)

使い方:
  bash cleangate-install.sh [オプション] [/path/to/cleangate-release.tar.gz]

選択できるオプション:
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
      shift
      ;;
  esac
done

# 1. 配布アーカイブの検出（引数 → 同ディレクトリ → USB 自動探索）
if [ -n "$ARCHIVE_PATH" ]; then
  if [ ! -f "$ARCHIVE_PATH" ]; then
    echo "[ERROR] 指定されたアーカイブが見つかりません: $ARCHIVE_PATH" >&2
    exit 1
  fi
elif [ -f "$SCRIPT_DIR/$ARCHIVE_NAME" ]; then
  ARCHIVE_PATH="$SCRIPT_DIR/$ARCHIVE_NAME"
else
  for base in "/run/media/$USER" "/media/$USER"; do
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
trap 'rm -rf "$STAGE_DIR"' EXIT

echo "[2/5] アーカイブを展開しています..."
tar -xzf "$ARCHIVE_PATH" -C "$STAGE_DIR"

if [ ! -f "$STAGE_DIR/app.py" ] || [ ! -d "$STAGE_DIR/src" ]; then
  echo "[ERROR] アーカイブ内容が不正です（app.py または src/ が見つかりません）。" >&2
  exit 1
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

# 単体ファイル反映
for file_name in app.py pyproject.toml requirements.txt cleangate-install.sh .streamlit/config.toml; do
  if [ -f "$STAGE_DIR/$file_name" ]; then
    cp "$STAGE_DIR/$file_name" "$APP_DIR/$file_name"
  fi
done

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
  dos2unix "$APP_DIR/cleangate-install.sh" "$APP_DIR/scripts/"*.sh >/dev/null 2>&1 || true
fi
chmod +x "$APP_DIR/cleangate-install.sh" "$APP_DIR/scripts/"*.sh 2>/dev/null || true

AFTER_TP_HASH="$(_hash_touchpad)"
TOUCHPAD_UPDATED=0
if [ "$BEFORE_TP_HASH" != "$AFTER_TP_HASH" ] || [ ! -x /usr/local/sbin/reload-touchpad ]; then
  TOUCHPAD_UPDATED=1
fi

AFTER_CLK_HASH="$(_hash_clock_helper)"
CLOCK_HELPER_UPDATED=0
if [ "$BEFORE_CLK_HASH" != "$AFTER_CLK_HASH" ] || [ ! -x /usr/local/sbin/cleangate-set-time ] || ! sudo -n -l /usr/local/sbin/cleangate-set-time >/dev/null 2>&1; then
  CLOCK_HELPER_UPDATED=1
fi

AFTER_FF_HASH="$(_hash_firefox_policy)"
FIREFOX_POLICY_UPDATED=0
if [ "$BEFORE_FF_HASH" != "$AFTER_FF_HASH" ] || [ ! -f /etc/firefox/policies/policies.json ]; then
  FIREFOX_POLICY_UPDATED=1
fi

# デスクトップアイコン・ランチャーが設置済みなら最新へ同期
if [ -d "$HOME/.local/share/applications" ] && [ -f "$APP_DIR/scripts/install-desktop-shortcuts.sh" ]; then
  bash "$APP_DIR/scripts/install-desktop-shortcuts.sh" >/dev/null 2>&1 || true
fi

echo "[4/5] 起動中の AI CleanGate (Streamlit) を安全に停止しています..."
pkill -f "streamlit run.*app\.py" 2>/dev/null || true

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
  (cd "$APP_DIR" && .venv/bin/python -m pytest -v)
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
  echo "         sudo bash ~/ai-cleangate/scripts/fix-touchpad-permanently.sh"
  echo "========================================================================"
  if [ -t 0 ]; then
    read -r -p "今すぐ sudo bash ~/ai-cleangate/scripts/fix-touchpad-permanently.sh を実行しますか？ [y/N]: " ans
    if [[ "$ans" =~ ^[yY]$ ]]; then
      sudo bash "$APP_DIR/scripts/fix-touchpad-permanently.sh"
    fi
  fi
else
  echo ""
  echo "[案内] fix-touchpad-permanently.sh / reload-touchpad.service を更新した場合は、"
  echo "       必ず以下を実行してシステム側へ反映してください："
  echo "         sudo bash ~/ai-cleangate/scripts/fix-touchpad-permanently.sh"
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
echo "[参考] 起動鍵 USB・自動ログイン設定は端末管理者が手動で管理します："
echo "       sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh status"
echo "       sudo bash ~/ai-cleangate/scripts/setup-kiosk-autologin.sh status \"\$USER\""
echo ""
echo "サイドバーの「AI CleanGate」アイコンをクリックして起動してください。"

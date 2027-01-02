# GEMINI.md - AI CleanGate プロジェクト固有ルール

> 共通ルールは `~/.gemini/GEMINI.md` および `~/.ai-home/RULES.md` を参照してください。
> 本ファイルには `ai-cleangate` プロジェクト固有の運用規律のみを記述します。

## バージョン・ビルド番号の更新ルール（必須）

- アプリケーションのコード・UI・設定を更新するたびに、コミット前に以下のコマンドを実行してバージョンおよびビルド番号をカウントアップすること：
  ```powershell
  python scripts/bump_version.py
  ```
- **バージョン表記規則（SSOT: `src/config.py`）**:
  - `APP_VERSION`: `X.YY` 形式（初期値 `1.01`、更新のたびに末尾の数字を 1 ずつカウントアップ：`1.01` → `1.02` → … → `1.99` → `2.00`）。
  - `APP_BUILD_NUMBER`: `YYYYMMDDNN` 形式（JST 年月日 8 桁＋当日連番 2 桁 `01`〜`99`）。同日内の再更新は末尾 2 桁を +1、日付が変われば `01` にリセット。
  - 画面表記: `Version X.YY (Build YYYYMMDDNN)`（`src/config.py` の `format_app_version()` を経由して表示）。
- **例外**: 営業資料・ドキュメント・開発用ベンチマーク／資料生成スクリプト（`docs/`, `assets/brand/BRAND_GUIDELINES.md`, `scripts/build_sales_deck.py`, `scripts/generate_deck_assets.py`, `scripts/deck_theme.py`, `scripts/benchmark_*.py` 等）のみの変更など、アプリケーション本体（`app.py`, `src/`, `config/`, `.streamlit/`, 配布・キオスク実行スクリプト, `assets/brand/` の画像資産）に影響しない変更時はカウントアップ不要。

## 配布スクリプト・改行コード規律

- シェルスクリプト（`cleangate-install.sh`, `scripts/*.sh`, `scripts/kiosk/*.sh`）、systemd ユニット（`*.service`）、および `.desktop` ファイルは **UTF-8（BOM なし）・LF 改行** を厳守する。
- PowerShell スクリプト（`scripts/*.ps1`）は **Windows PowerShell 5.1 と PowerShell 7.x の両対応**（`#Requires -Version 5.1`、`PSNativeCommandUseErrorActionPreference` 制御、`.NET` BCL ベース実装、日本語リテラル保護のため **UTF-8 BOM 付き**）を厳守し、ランチャー（`cleangate-bundle.bat`）は `pwsh`（7.x）優先・`powershell`（5.1）フォールバックとする。
- UI 上で禁止用語「エアギャップ」は使用せず、平易な日本語（「外部通信 遮断中」等）を使用する。

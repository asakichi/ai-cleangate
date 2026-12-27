# 評価用 iiyama ノート PC（NS70MU）Ubuntu 新規インストール手順書

本手順書は、AI CleanGate（匿名化サーバー）の初期評価機（iiyama PC `NS70MU`）へ Ubuntu Desktop 26.04.1 LTS を新規インストールし、実機での初期確認を行うまでの実施記録兼再現手順である。

---

## 1. 対象環境・採用方針

- **対象端末**: MouseComputer（iiyama）`NS70MU`（Core i7-1165G7 / RAM 32.0 GB / Intel Iris Xe / NVMe SSD 512GB `INTEL SSDPEKNW512G8`）【確認済み】
- **採用 OS**: Ubuntu Desktop **26.04.1 LTS**（`ubuntu-26.04.1-desktop-amd64.iso`）【確認済み】
- **導入方式**: **既存 SSD 単体置換（案2）**（既存 Windows 11 を完全消去し、**LVM + LUKS パスフレーズ暗号化** で構築）【確認済み】

---

## 2. 事前準備（既存 Windows 11 側）

1. **データ退避**: `C:\Users\yoshi` 等のローカルデータを外部／クラウドへ退避（Google Drive 等の同期完了を確認）。
2. **回復準備（任意）**: 将来 Windows 11 へ戻す可能性がある場合は、回復ドライブを作成し、ライセンスのアカウント紐付けを確認。
3. **高速スタートアップ無効化**: コントロールパネル ➔ 電源オプションから無効化（UEFI 起動を安定させるため）。

---

## 3. インストール用 USB メモリの作成（8GB 以上・推奨 16GB）

1. **ISO と公式ハッシュ値の取得**:
   - Ubuntu Desktop 26.04.1 LTS（https://ubuntu.com/download/desktop）から ISO をダウンロード。
   - 公式ディレクトリ（https://releases.ubuntu.com/26.04/）から `SHA256SUMS` を取得。
2. **SHA-256 改ざん検証（PowerShell）**:
   ```powershell
   Invoke-WebRequest -Uri "https://releases.ubuntu.com/26.04/SHA256SUMS" -OutFile "D:\Downloads\SHA256SUMS"
   $local = (Get-FileHash -Path "D:\Downloads\ubuntu-26.04.1-desktop-amd64.iso" -Algorithm SHA256).Hash.ToLower()
   $line = Get-Content "D:\Downloads\SHA256SUMS" | Where-Object { $_ -match "ubuntu-26\.04\.1-desktop-amd64\.iso" }
   $official = ($line.Trim() -split "\s+")[0].ToLower()
   Write-Host "Match: $($official -eq $local)"
   ```
   - 実測値：`601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f`（公式と完全一致を確認済み）【確認済み】
3. **Rufus での書き込み**:
   - デバイス：対象 USB メモリ
   - ブートの種類：`ubuntu-26.04.1-desktop-amd64.iso`
   - パーティション構成：**`GPT`** ／ ターゲットシステム：**`UEFI（CSM 無効）`**
   - 確認ダイアログは **`ISO イメージモードで書き込む（推奨）`** を選択。

---

## 4. BIOS / UEFI 設定と USB 起動（InsydeH2O）

1. USB メモリを挿し、Windows の **設定 ➔ システム ➔ 回復 ➔「今すぐ再起動」➔ トラブルシューティング ➔ 詳細オプション ➔ UEFI ファームウェアの設定 ➔ 再起動** で BIOS 画面へ入る。
2. **ネットワークブート等の無効化（推奨）**:
   - `UEFI Setting Network Stack` ➔ **`Disabled`**
   - `PXE Boot capability` ➔ **`Disabled`**
   - `EFI PXE 0 for IPV4` ➔ **`Disabled`**（または起動順位を最下位へ）
3. **USB 起動設定（`BIOS > EFI` 起動順位）**:
   - 本機 BIOS では Ubuntu インストール USB が **`Linpus Lite`** と表示される【確認済み】。
   - **`Linpus Lite` を最上位（1 番目）** に移動（`Windows Boot Manager` は `Enabled` のままで可）。
   - `F10`（保存して再起動）で起動し、GRUB メニューで **`Try or Install Ubuntu`** を選択。

---

## 5. Ubuntu 26.04.1 LTS インストーラー設定一覧

| ステップ | 選択内容 | 補足・注意点 |
| :--- | :--- | :--- |
| 1. 言語 | **`日本語`** | — |
| 2. キーボード | レイアウト **`Japanese`** ／ バリアント **`Japanese`** | 下部テスト欄で `@` `:` `\` `_` の配列を確認 |
| 3. ネット接続 | **Wi-Fi に接続**（初期導入後に遮断する方針） | 完全オフライン手順を最初から試す場合は「接続しない」 |
| 4. インストーラー更新 | **`今すぐ更新`** | エラー時のみスキップ可 |
| 5. インストール種類 | **`対話的インストール`** | — |
| 6. アプリケーション | **`既定の選択（最小構成）`** | 不要な Office 等を入れない |
| 7. 追加ソフトウェア | **チェックなし** | Intel 内蔵 GPU・AX201 は標準カーネルで動作 |
| 8. ディスク設定 | **`ディスクを削除して Ubuntu をインストール`** | 既存 Windows でデバイスの暗号化有効時は「BitLocker を検出」が出るが、全消去の案2ではそのまま進行可【確認済み】 |
| 9. 暗号化（高度な機能） | **`LVM と暗号化（パスフレーズ方式 / LUKS）`** | **「TPM ベース FDE」は選ばない**（後の通信遮断・BIOS 変更でのロック回避のため） |
| 10. セキュリティキー | 半角英大小＋数字中心で **12〜16 文字以上** | 全角不可・特殊記号は `.` `-` 程度に留める（起動前の配列差異対策）。**必ず紙等へ控えを保管** |
| 11. アカウント設定 | 例：ホスト名 `ai-cleangate-eval`、ユーザー名 `cleangate` 等 | 「ログイン時にパスワードを要求する」は有効のまま |
| 12. タイムゾーン | **`Asia/Tokyo`** | — |

- 完了後、**「今すぐ再起動」** ➔ 画面に **`Please remove the installation medium, then press ENTER:`** と表示されたタイミングで USB を抜き、`Enter` を押す。

---

## 6. 初回起動・基本調整（実施済み・確認ポイント）

1. **ログイン**: **LUKS パスフレーズ** ➔ **ユーザーパスワード** の順で入力。
2. **初回ウィザード**: Ubuntu Pro はスキップ、システム情報送信（テレメトリ）は「いいえ」。
3. **実機認識確認**:
   ```bash
   lsb_release -a; uname -r; free -h; lsblk -f
   lspci -nnk | grep -A3 -E "Network|Ethernet"
   ```
4. **端末（Ptyxis）のフォントサイズ変更**（26.04 LTS 標準端末は `Ptyxis`）【確認済み】:
   ```bash
   gsettings set org.gnome.Ptyxis use-system-font false
   gsettings set org.gnome.Ptyxis font-name "Monospace 14"
   ```
5. **タッチパッド（`FTCS1000:00 2808:0102 TouchPad`）確認**:
   - カーネル上は `FTCS1000 TouchPad` として認識済み（`ETD0464` が出なくても正常）【確認済み】。
   - **対応済み記録**: 2 本指スクロールが不安定だった課題は、後続の Step 1 にて [scripts/fix-touchpad-permanently.sh](../scripts/fix-touchpad-permanently.sh) および [scripts/reload-touchpad.service](../scripts/reload-touchpad.service) により恒久対策済み（詳細：[setup_step1_record.md](setup_step1_record.md) §2.1）。
6. **日本語入力設定（言語サポート・IBus 確認）**:
   ※ 追加パッケージの取得を伴うため、オンライン状態（エアギャップ化前）に実施する。
   1. アプリ一覧（または設定）から **「言語サポート（Language Support）」** を開く。
   2. **「言語サポートが完全にはインストールされていません」** と表示されたら **「インストール」** をクリックする。
   3. 画面下部の **「キーボード入力に使うIMシステム」** が **`IBus`** になっていることを確認して閉じる。

---

## 7. 次フェーズ実施記録（完了済み：運用ハードニング ＆ 評価環境構築）

OS 導入に続く Step 1（初期パッケージ導入・自動更新停止・`cleangate-airgap` 通信遮断・タッチパッド恒久対策）は完了済み（詳細：[setup_step1_record.md](setup_step1_record.md)）。

---

## 8. AI CleanGate アプリ導入・オフライン更新・納品前チェック手順（現行標準）

OS 導入後のアプリ本体セットアップおよびオフライン更新は、以下の標準手順で行う（詳細正本：[specs/data_exchange_spec.md](../specs/data_exchange_spec.md)）。

### 8.1 初回 Python 環境構築（オンライン先行・エアギャップ化前）
```bash
mkdir -p ~/ai-cleangate && cd ~/ai-cleangate
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m spacy download ja_core_news_md
```
> 必須依存パッケージの SSOT は [requirements.txt](../requirements.txt)（`streamlit`, `pandas`, `presidio-analyzer`, `presidio-anonymizer`, `spacy`, `python-docx`, `openpyxl`, `pypdf`, `cryptography`, `pytest`）。

### 8.2 Windows 開発機での配布 USB 作成
```powershell
# 変更コミット済み状態で実行（PowerShell 7.x 優先・5.1 フォールバック、41項目標準ホワイトリスト出力）
.\cleangate-bundle.bat
```
USB の `UPDATE/` 配下へ `cleangate-release.tar.gz`・`.sha256`・`cleangate-install.sh`・`RELEASE_INFO.txt` が生成される。

### 8.3 Ubuntu 側でのアプリ導入・更新・システム反映
```bash
# 初回導入（環境により /media/$USER/）
bash /run/media/$USER/<USB名>/UPDATE/cleangate-install.sh

# 2回目以降の通常更新（.venv / DATA / 既存 local_dictionary.json / plan_policy.json は自動保護）
bash ~/ai-cleangate/cleangate-install.sh
```
`cleangate-install.sh` は SHA-256 検証 ➔ コード・スクリプト・テスト・`assets/` 同期 ➔ `RELEASE_INFO.txt` ローカル配置 ➔ デスクトップショートカット再同期（`install-desktop-shortcuts.sh`）➔ `.venv` 依存パッケージチェック ➔ `pytest -v` 実行 ➔ システム側設定 3 種（未適用・更新時に対話案内）を順に実施する：
1. タッチパッド恒久対策：`sudo bash ~/ai-cleangate/scripts/fix-touchpad-permanently.sh`（対象機種時）
2. オフライン時刻校正ヘルパー：`sudo bash ~/ai-cleangate/scripts/setup-clock-helper.sh "$USER"`（`/usr/local/sbin/cleangate-set-time` ＋ `/etc/sudoers.d/cleangate-time`）
3. Firefox エンタープライズポリシー：`sudo bash ~/ai-cleangate/scripts/setup-firefox-policy.sh`（パスワード保存・自動生成・フォーム履歴を `/etc/firefox/policies/policies.json` でロック無効化）

### 8.4 外部通信遮断（エアギャップ化）＆ 外販納品前必須チェック
1. **通信遮断適用**: `sudo bash ~/ai-cleangate/scripts/cleangate-airgap.sh on` → `sudo reboot` → `sudo cleangate-airgap status` で完全遮断を確認。
2. **起動・終了・バージョン確認**: サイドバーの「`AI CleanGate`」アイコンから起動し、フッターに `Version X.YY (Build YYYYMMDDNN)` が表示されること、「`電源オフ / 再起動`」メニュー（`cleangate-power-menu.sh`）が機能することを確認。
3. **【外販納品前必須】顧客別設定置換チェック**:
   - `config/local_dictionary.json`：開発・評価リポジトリ同梱の評価用地域語句を、**必ず顧客別の初期固有辞書へ置換**してから初回起動（`dictionary.db` 初期シード生成）を行うこと。
   - `config/plan_policy.json`：契約プランに応じて `standard`（1825 日）または `direct`（7 日）へ設定されていることを確認すること。

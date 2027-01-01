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

> [!IMPORTANT]
> **キオスク専用機構成へ移行済みの評価機・納品機について**:
> キオスク化後は 3 アカウント分離構成（保守管理者 `cg-admin` ／ 利用者・画面表示専用 `cleangate` ／ アプリ実行専用 `streamlit-svc`）および `/opt/ai-cleangate` 配置へ移行します。
> キオスク構成でのオフライン更新・USB の安全なマウント／アンマウント（`sudo cleangate-usb mount` / `umount`）・承認 USB 管理・出荷前検証の最新手順は、[specs/kiosk_spec.md](../specs/kiosk_spec.md) および [docs/kiosk_pentest_checklist.md](kiosk_pentest_checklist.md) を正本として参照してください（以下の §8.1〜§8.5 はキオスク化前の通常デスクトップ初期構築時の手順記録です）。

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
# 変更コミット済み状態で実行（PowerShell 7.x 優先・5.1 フォールバック、67項目標準ホワイトリスト出力／-WithBenchmarks 指定時 72項目）
.\cleangate-bundle.bat
```
USB の `UPDATE/` 配下へ `cleangate-release.tar.gz`・`.sha256`・`cleangate-install.sh`・`RELEASE_INFO.txt` が生成される。

### 8.3 Ubuntu 側でのアプリ導入・更新・システム反映
```bash
# 初回導入（環境により /media/$USER/）
bash /run/media/$USER/<USB名>/UPDATE/cleangate-install.sh

# 2回目以降の通常更新（.venv / DATA / 既存 local_dictionary.json / plan_policy.json / .custom_dict_categories は自動保護）
bash ~/ai-cleangate/cleangate-install.sh

# オプション確認（インストール先指定 --app-dir / custom-categories の有効化 --with-custom-categories / 無効化 --without-custom-categories 等）
bash ~/ai-cleangate/cleangate-install.sh --help
```
> 既定（オプションなし）では `config/.custom_dict_categories` を新規配置しません（配置済みの契約端末では既存設定を保持）。有効化・無効化を切り替える場合のみ `--with-custom-categories` / `--without-custom-categories` を指定し、完了時に表示される `custom-categories` の適用状態を確認してください。また、アーカイブ内に新版 `cleangate-install.sh` が含まれる場合は、構文検証のうえ 1 回限り新版プロセスへ自動切替（自己再実行）して最新配備処理を適用します。
`cleangate-install.sh` は SHA-256 検証 ➔ コード・スクリプト・テスト・`assets/` 同期 ➔ `RELEASE_INFO.txt` ローカル配置 ➔ デスクトップショートカット再同期（`install-desktop-shortcuts.sh`）➔ `.venv` 依存パッケージチェック ➔ `pytest -v` 実行 ➔ システム側設定 3 種（未適用・更新時に対話案内）を順に実施する：
1. タッチパッド恒久対策：`sudo bash ~/ai-cleangate/scripts/fix-touchpad-permanently.sh`（対象機種時）
2. オフライン時刻校正ヘルパー：`sudo bash ~/ai-cleangate/scripts/setup-clock-helper.sh "$USER"`（`/usr/local/sbin/cleangate-set-time` ＋ `/etc/sudoers.d/cleangate-time`）
3. Firefox エンタープライズポリシー：`sudo bash ~/ai-cleangate/scripts/setup-firefox-policy.sh`（パスワード保存・自動生成・フォーム履歴を `/etc/firefox/policies/policies.json` でロック無効化）

あわせて完了時に、任意導入の起動鍵 USB（`scripts/cleangate-bootkey.sh`）および OS 自動ログイン・自動起動（`scripts/setup-kiosk-autologin.sh`）の参考案内を表示する（詳細は §8.5）。

### 8.4 外部通信遮断（エアギャップ化）＆ 外販納品前必須チェック
1. **通信遮断適用**: `sudo bash ~/ai-cleangate/scripts/cleangate-airgap.sh on` → `sudo reboot` → `sudo cleangate-airgap status` で完全遮断を確認。
2. **起動・終了・バージョン確認**: サイドバーの「`AI CleanGate`」アイコンから起動し、フッターに `Version X.YY (Build YYYYMMDDNN)` が表示されること、「`電源オフ / 再起動`」メニュー（`cleangate-power-menu.sh`）が機能することを確認。
3. **【外販納品前必須】顧客別設定置換チェック**:
   - `config/local_dictionary.json`：開発・評価リポジトリ同梱の評価用地域語句を、**必ず顧客別の初期固有辞書へ置換**してから初回起動（`dictionary.db` 初期シード生成）を行うこと。
   - `config/plan_policy.json`：契約プランに応じて `standard`（1825 日）または `direct`（7 日）へ設定されていることを確認すること。

---

### 8.5 起動鍵 USB（LUKS 自動復号）および OS 自動ログイン・AI CleanGate 自動起動（標準運用）

現場職員が毎朝黒画面の LUKS パスフレーズや OS パスワードを手入力せずに安全起動できるよう、**起動鍵 USB（生涯オフライン専用）**と**データ交換用 USB**を物理分離し、OS 自動ログイン＋AI CleanGate 自動起動（個人 PIN 認証）を組み合わせる標準構成を導入できる（Ubuntu Desktop 26.04.1 LTS / `dracut` 環境にて実機確認済み【確認済み】）。

#### ① USB の役割分離と物理ラベル表記例
| USB の役割 | フォーマット / ボリュームラベル | 運用・保管ルール | 物理シール表記例 |
| :--- | :--- | :--- | :--- |
| **正鍵 USB（スロット 1）** | `ext4` / `LABEL=CG_BOOTKEY` | **生涯オフライン専用**（オンライン Windows PC 接続厳禁）。起動完了後はそのまま抜いて施錠保管可 | `CG 起動鍵（正鍵 / Primary Key #1）` |
| **予備合鍵 USB（スロット 2）** | `ext4` / `LABEL=CG_BOOTKEY` | **生涯オフライン専用**・独立鍵（同一ラベルのため紛失時も設定変更不要で即切替可）。管理者金庫に常時保管 | `CG 起動鍵（予備 / Spare Key #2）` |
| **データ交換用 USB** | `exFAT` | Windows ⇔ CleanGate のファイル受渡・オフライン更新専用（起動鍵と色分け管理） | `データ受渡用（Data USB）` |

#### ② 起動鍵 USB の登録・管理（[scripts/cleangate-bootkey.sh](../scripts/cleangate-bootkey.sh)）
- **前提**: LUKS スロット 0（従来の手動パスフレーズ）は永久保護され、スクリプトからは削除不可。起動鍵 USB はスクリプト実行時に `GPT + ext4 (LABEL=CG_BOOTKEY)` で初期化され、4096 バイトの高エントロピー鍵（`/cleangate.key`・`0400`）を格納する。
- **OS 起動後の非表示化**: `/etc/udev/rules.d/99-cleangate-bootkey.rules`（`UDISKS_IGNORE=1`）により、OS 起動後は自動マウントされず、デスクトップおよび AI CleanGate の USB 一覧からも完全除外される。そのため **OS 起動完了後は「安全な取り外し」操作なしでそのまま引き抜いて金庫保管できる**（稼働中・スリープ復帰時もそのまま動作）。

```bash
# 1. 事前状態確認（対象 LUKS デバイス・有効スロット・initramfs 方式）
sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh status

# 2. 正鍵 USB の登録（市販 USB を挿して実行・対話的にデバイス選択＋YES確認＋手動パスフレーズ入力）
sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh enroll --role primary --memo "正鍵USB-1号"

# 3. 予備合鍵 USB の登録（任意・2本目の別 USB を挿して実行・既定スロット 2 へ独立登録）
sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh enroll --role spare --memo "予備鍵USB-2号"

# 4. 登録済み USB を消去せず設定・initramfs 再適用＆管理台帳同期（カーネル更新後や復旧時）
sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh sync --slot 1 --role primary --memo "正鍵USB-1号"

# 5. 紛失した起動鍵 USB のスロットのみ無効化（スロット 0 は削除不可）
sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh revoke 1

# 6. 自動復号設定を初期バックアップへ完全ロールバック（手動パスフレーズ運用へ戻す）
sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh disable
```

> [!NOTE]
> - Ubuntu 26.04.1 LTS では `dracut`＋`systemd-cryptsetup`（`/etc/crypttab` に `/cleangate.key:LABEL=CG_BOOTKEY luks,keyfile-timeout=8s`、`90-cleangate-bootkey.conf` で `usb_storage` 等を同梱）を使用する。従来 `initramfs-tools` 環境も自動判定してフォールバック `keyscript` で対応する。
> - `dracut` 再生成時は `/boot/vmlinuz-*` と `modules.dep` の両方が実在する有効カーネルのみ個別再生成し、旧カーネルの残骸ディレクトリ（例：`/usr/lib/modules/7.0.0-30-generic`）は `[WARN]` を出して自動スキップする。また再生成直後に `lsinitrd` で `crypttab`・`usb-storage`・`ext4`（Ubuntu 標準カーネルのビルトイン `modules.builtin` 含む）の同梱を自動検査する。
> - **未挿し／挿し忘れ時の挙動**: 起動鍵 USB を挿さずに電源投入すると約 8 秒後に従来の手動パスフレーズ入力画面へ自動フォールバックする。電源オン直後（GRUB 表示中または 8 秒以内）に挿せば自動復号され、8 秒経過後にパスワード画面が出た場合は「正鍵 USB を挿して `Ctrl+Alt+Del` 再起動」または「手動パスフレーズ（スロット 0）入力」で起動できる。

#### ③ OS 自動ログイン ＆ AI CleanGate 自動起動（[scripts/setup-kiosk-autologin.sh](../scripts/setup-kiosk-autologin.sh)）
- まず上記 ② の状態で **「正鍵 USB 挿し再起動（自動復号）」** と **「正鍵 USB 抜き再起動（約 8 秒後手動パスフレーズ入力へフォールバック）」** の 2 パターンが正常動作することを確認してから、以下を実行する。

```bash
# OS 自動ログイン (GDM3) ＋ CleanGate 自動起動 ＋ 日中OSロック抑止を一括有効化
sudo bash ~/ai-cleangate/scripts/setup-kiosk-autologin.sh enable "$USER"

# 状態確認 / 解除（元の手動 OS ログインへ戻す）
sudo bash ~/ai-cleangate/scripts/setup-kiosk-autologin.sh status "$USER"
sudo bash ~/ai-cleangate/scripts/setup-kiosk-autologin.sh disable "$USER"
```

- 既定では認証を **「朝＝起動鍵 USB（LUKS）」「日中＝CleanGate 無操作 3 分自動ロック＋個人 PIN（4〜6 桁）」** に一本化するため、日中スタンバイ復帰時の OS 画面ロックを抑止する（OS 側ロックを残したい場合は `--keep-os-lock` を付与。※GNOME キーリングのロック解除画面抑止は同スクリプトでは行わず、キオスク専用機モードの Chrome `--password-store=basic` 側で実装している）。
- 起動時は `~/.config/autostart/cleangate-ui-autostart.desktop`（`X-GNOME-Autostart-Delay=3` ＋ `scripts/launch-cleangate-ui.sh --autostart`）で CleanGate が自動起動し、`zenity --progress` による起動中表示ののち Firefox で PIN 入力画面が開く。
- 終了時の「電源オフ / 再起動」メニュー（[scripts/cleangate-power-menu.sh](../scripts/cleangate-power-menu.sh)）には、電源オフ後の起動鍵 USB 抜去・金庫保管のリマインドを表示する。

#### ④ 実機検証結果（2026-12-30〜31・`iiyama NS70MU` / Ubuntu 26.04.1 LTS / `7.0.0-56-generic`）【確認済み】
- 正鍵 USB（スロット 1）挿し再起動：LUKS パスフレーズ入力・OS パスワード入力・クリックゼロで CleanGate の PIN 画面まで自動到達、GNOME キーリング警告なし、デスクトップおよび CleanGate USB 一覧に起動鍵 USB 非表示（未マウント）を確認。
- 正鍵 USB 抜き再起動：約 8 秒後に手動パスフレーズ（スロット 0）入力画面へ自動フォールバックし、パスフレーズ入力で正常起動することを確認。
- `Version 1.05` USB 直接選択 UI：プルダウン外側クリックによるキャンセル＆初期状態復帰、`🔄 USB を再読み込み` ボタンのプルダウン直上配置を実機ブラウザで確認。

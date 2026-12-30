# AI CleanGate セットアップ記録：Step 1（評価環境構築・ハードニング・運用基盤整備）

本ドキュメントは、AI CleanGate 評価検証機（iiyama `NS70MU` / Ubuntu Desktop 26.04.1 LTS）における **セットアップ Step 1** の完了記録である。
続く MVP（最小試作）の構築・オフライン評価は **セットアップ Step 2** として記録する。

---

## 1. 対象環境・前提

- **評価検証機**: MouseComputer（iiyama）`NS70MU`（Core i7-1165G7 / RAM 32.0 GB / NVMe SSD 512GB）
- **OS**: Ubuntu Desktop 26.04.1 LTS（LVM + LUKS パスフレーズ暗号化、BIOS ネットワークブート無効化済み）
- **構築方針**: **案 A（オンライン先行）** — パッケージおよび日本語 NER モデルを先行導入した上で、自動更新停止・通信完全遮断（エアギャップ化）を実施。
- **参照ドキュメント**:
  - [ubuntu_install_guide.md](ubuntu_install_guide.md)
  - [handover_20261212.md](handover_20261212.md)
  - [data_exchange_spec.md](../specs/data_exchange_spec.md)

---

## 2. Step 1 完了事項（実機確認済み）

### 2.1 タッチパッド（`FTCS1000:00 2808:0102`）2 本指スクロール安定化
- `hid-multitouch` にバインドされているものの、起動時・サスペンド復帰時等の初期化タイミングで 2 本指スクロールが外れる特性を確認。
- `gsettings` 設定（`two-finger-scrolling-enabled true` / `edge-scrolling-enabled false`）に加え、`i2c_hid_acpi` / `i2c_hid` / `hid_multitouch` の完全リロードを行う [fix-touchpad-permanently.sh](../scripts/fix-touchpad-permanently.sh) および [reload-touchpad.service](../scripts/reload-touchpad.service) により、`/usr/local/sbin/reload-touchpad`・省電力無効化 udev ルール・起動時＆サスペンド復帰時サービスを有効化。
- **更新時の必須ルール**: `fix-touchpad-permanently.sh` または `reload-touchpad.service` を更新した後は、コード反映（`cleangate-install.sh`）だけで終わらせず、**必ず `sudo bash ~/ai-cleangate/scripts/fix-touchpad-permanently.sh` を再実行**してシステム側（`/usr/local/sbin/`・`/etc/systemd/system/`）へ反映する（`cleangate-install.sh` 完了時にも自動検知・案内を表示する）。
- **確認結果**: 再起動およびサスペンド復帰時の 2 本指スクロール復帰方法を確認済み。

### 2.2 評価環境パッケージ・日本語 NER モデルの導入
- **OS パッケージ（`apt`）**:
  - `git`, `curl`, `wget`, `build-essential`, `python3-venv`, `python3-pip`, `python3-dev`, `sqlite3`, `libinput-tools`, `exfatprogs`, `dos2unix`（`universe` 有効化後に導入）
- **Python 仮想環境（`~/ai-cleangate/.venv`）**:
  - Step 1 当時導入：`presidio-analyzer`, `presidio-anonymizer`, `spacy`, `streamlit`, `python-docx`, `openpyxl`, `pypdf`, `pytest`
  - ※現行の必須パッケージ正本は [requirements.txt](../requirements.txt)（`pandas`・BCP 暗号化用 `cryptography` を追加済み）。
  - 日本語 NER モデル `ja_core_news_md` を導入し、`spacy.load('ja_core_news_md')` ➔ `OK: core_news_md` を確認済み。

### 2.3 エアギャップ・自動更新停止切り替えスクリプトの導入
- 評価検証機でのメンテナンス性と厳格な遮断を両立するため、切り替えスクリプト [cleangate-airgap.sh](../scripts/cleangate-airgap.sh) を `/usr/local/sbin/cleangate-airgap` に設置。
- 主な機能：
  - `sudo cleangate-airgap on`：`rfkill block all`、自動更新タイマー・ネットワーク系サービスの停止＆マスク、通信カーネルモジュール（`iwlwifi` / `btusb` / `r8169` / `e1000e` 等）の blacklist 化、`initramfs` 更新
  - `sudo cleangate-airgap off`：オンライン検証モードへの復帰
  - `sudo cleangate-airgap status`：現在の遮断状態・`ip -br addr`・`lsmod`・各サービス状態の確認
- **確認結果**: `sudo cleangate-airgap on` 実行および `sudo reboot` 後、エアギャップ ON 状態を確認済み。
- **メンテナンス時の OS 更新手順**: エアギャップ解除〜OS 一括アップグレード〜動作確認〜再遮断の一連手順は末尾の **§5** を参照。

### 2.4 Windows ⇔ Ubuntu データ受け渡し・コード更新仕様の策定
- [.gitattributes](../.gitattributes) を追加し、テキストファイル・スクリプトの改行コードを `LF` に統一。
- [data_exchange_spec.md](../specs/data_exchange_spec.md) を作成し、以下を規定：
  - 媒体フォーマット：`exFAT`、文字コード：`UTF-8（BOM なし）`、改行コード：`LF`
  - Ubuntu 26.04 実機での USB マウント先：`/run/media/$USER/` 配下（実機確認済み）
  - USB メモリ側フォルダ（Step 1 当時の最小構成）：`DATA/01_RawData/`・`DATA/04_CleanData/`（※現行はフォルダ不問読込＋`安全化済み/`・`要確認_隔離/`・`監査ログ_出力/`・`辞書_出力/`・`バックアップ_出力/` 自動生成へ拡張済み。最新正本は [data_exchange_spec.md](../specs/data_exchange_spec.md) 参照）
  - Ubuntu ローカル側フォルダ：`01_RawData/`・`02_Processing/`・`03_Anonymized/`・`04_CleanData/`・`05_Error_Files/`（※現行は永続 `db/` 追加済み）
  - オフラインコード更新手法：Step 1 当時は `git bundle` または直接コピー（※現行標準は `cleangate-bundle.bat` ＋ `cleangate-install.sh`）

### 2.5 デスクトップ操作性・運用補助（サイドバーアイコン設置）
- USB の安全な取り外しは Ubuntu 標準の「右クリック ➔ 取り外し」を利用。
- 誤操作防止の確認ダイアログ付きで PC を終了できるアイコンを [cleangate-shutdown.desktop](../scripts/desktop/cleangate-shutdown.desktop) として作成し、[install-desktop-shortcuts.sh](../scripts/install-desktop-shortcuts.sh)（および `gsettings set org.gnome.shell favorite-apps`）によりサイドバーへ設置完了（Step 1 当時は `gnome-session-quit --power-off` 単体だったが、現行は [scripts/cleangate-power-menu.sh](../scripts/cleangate-power-menu.sh) による「`電源オフ / 再起動`」選択メニューへ拡張済み）。

---

## 3. Step 1 成果物一覧（リポジトリ内）

- [.gitattributes](../.gitattributes)
- [specs/data_exchange_spec.md](../specs/data_exchange_spec.md)
- [docs/setup_step1_record.md](setup_step1_record.md)（本ファイル）
- [scripts/cleangate-airgap.sh](../scripts/cleangate-airgap.sh)
- [scripts/fix-touchpad-permanently.sh](../scripts/fix-touchpad-permanently.sh)
- [scripts/reload-touchpad.service](../scripts/reload-touchpad.service)
- [scripts/desktop/cleangate-shutdown.desktop](../scripts/desktop/cleangate-shutdown.desktop)
- [scripts/install-desktop-shortcuts.sh](../scripts/install-desktop-shortcuts.sh)

---

## 4. 次回作業：セットアップ Step 2（予定）

1. **最小試作（MVP）の実装**（仕様書 8.2.4 準拠）
   - `DATA/01_RawData` 〜 `05_Error_Files` に対応した匿名化エンジン（Presidio + `ja_core_news_md` + 正規表現・地元辞書）
   - 別方式による出力前再検査、SQLite 監査ログ、Streamlit ローカル Web UI
2. **オフライン搬入・実機動作確認**
   - `git bundle`（または USB コピー）により、`cleangate-airgap on` のまま評価機へ MVP を搬入し動作検証
3. **日本語ダミーデータでの精度・速度評価**
   - 検出漏れ率・誤検出率・CPU 処理時間の測定（仕様書 8.2.5 / 8.2.6）

---

## 5. 運用メンテナンス手順：OS パッケージ一括アップグレード（エアギャップ解除〜再遮断）

メンテナンス等で評価機（Ubuntu）を一時的にオンラインへ復帰し、アップグレード可能な OS パッケージを一括適用してから再び物理エアギャップ（通信完全遮断）へ戻す標準手順。

### 5.1 実行コマンド（Ubuntu 端末）

```bash
# 1. エアギャップ解除（Wi-Fi 等が認識されない場合はここで sudo reboot）
sudo cleangate-airgap off

# 2. APT パッケージの全アップグレード ＋ 不要パッケージ整理
#    ※ 削除対象を事前確認したい場合は先に `sudo apt full-upgrade --dry-run` を実行
sudo apt update && sudo apt full-upgrade -y && sudo apt autoremove -y

# 3. （必要時）Firefox 等の Snap パッケージも最新化
sudo snap refresh
```

カーネル更新が入った場合は、ここで一度 `sudo reboot` を実行してから以下を実施する。

```bash
# 4. 動作検証（.venv およびユニットテストが正常に通ることを確認）
cd ~/ai-cleangate && .venv/bin/python -m pytest -v

# 5. エアギャップ再有効化（新カーネルの initramfs にも通信モジュール blacklist を反映）
sudo cleangate-airgap on
sudo reboot

# 6. 再起動後、完全遮断を確認
sudo cleangate-airgap status
```

> [!NOTE]
> 万一 `/usr/local/sbin/cleangate-airgap` が見つからない端末では、リポジトリ内のスクリプトを直接指定する：
> `sudo bash ~/ai-cleangate/scripts/cleangate-airgap.sh {on|off|status}`

### 5.2 実施時の注意点

- **再遮断の順序**: `sudo cleangate-airgap on` は必ず `full-upgrade`（およびカーネル更新時の再起動）の**後**に実行する。新カーネル起動後に initramfs 再生成が走ることで、通信カーネルモジュールの blacklist が新カーネルへ確実に反映される。
- **旧カーネルモジュール残骸の確認（Ubuntu 26.04 / `dracut` での実機教訓）**:
  - `apt full-upgrade` や `apt autoremove` を重ねた環境では、削除済み旧カーネルの空ディレクトリ（例：`/usr/lib/modules/7.0.0-30-generic`）が `/usr/lib/modules/` に残ることがある。
  - [cleangate-bootkey.sh](../scripts/cleangate-bootkey.sh)（`Version 1.07` 以降）は `/boot/vmlinuz-*` と `modules.dep` の両方が実在する有効カーネルのみを `dracut` 再生成対象とし、残骸は自動スキップする。
  - 不要な残骸を任意で整理する場合は、稼働中カーネル（`uname -r`）および予備カーネル（`/boot/initrd.img.old`）でないことを確認したうえで、`ls -la /usr/lib/modules/<旧バージョン>`・`dpkg -l '*<旧バージョン>*'` ➔ 該当があれば `sudo apt purge '*<旧バージョン>*'` ➔ 空ディレクトリのみ `sudo rmdir /usr/lib/modules/<旧バージョン>` の順で安全に削除する。
- **再起動後の実機確認**: `sudo cleangate-airgap status` による完全遮断確認とあわせ、以下が維持されていることを確認する。
  - 評価機固有の **2 本指スクロール（`reload-touchpad.service`）**
  - **起動鍵 USB 自動復号設定**（導入済み端末）：`sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh status` を確認し、カーネル更新後に initramfs を再同期したい場合は `sudo bash ~/ai-cleangate/scripts/cleangate-bootkey.sh sync` を実行する（詳細：[ubuntu_install_guide.md](ubuntu_install_guide.md) §8.5）。
  - **AI CleanGate（自動起動またはサイドバーアイコン）の起動**。

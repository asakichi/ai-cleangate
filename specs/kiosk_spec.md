# AI CleanGate キオスク端末化 設計・運用仕様書（SSOT）

- **文書版数**: v1.1（Version 1.39 実装同期：GNOME Shell 50・`cleangate-usb`・`cleangate-ime-test`・`priv_helper`・`audit-kiosk` 仕様反映版）
- **作成日**: 2027-01-01（最終改訂：2027-01-02）
- **位置づけ**: 本書は、オフライン専用匿名化端末 **AI CleanGate** を [Ubuntu Streamlitキオスク構築ガイド.md](../docs/research/Ubuntu%20Streamlit%E3%82%AD%E3%82%AA%E3%82%B9%E3%82%AF%E6%A7%8B%E7%AF%89%E3%82%AC%E3%82%A4%E3%83%89.md) の 5 層多層防御原則に基づきキオスク専用機化するための技術仕様・権限分離・例外統制・運用保守手順の単一参照正本（SSOT）である。
- **関連文書**: [audit_and_auth_spec.md](audit_and_auth_spec.md) / [data_exchange_spec.md](data_exchange_spec.md) / [commercial_spec.md](commercial_spec.md) / [database_spec.md](database_spec.md) / [kiosk_pentest_checklist.md](../docs/kiosk_pentest_checklist.md)
- **事実区分表記**: 実測・一次確認済み事項を `【確認済み】`、実機検証待ち事項を `【未検証】`、推測・目安を `【推測】` と明示する。

---

## 1. 確定設計方針（5 大トレードオフ合意）

| 項目 | 確定採用方針 | 採用理由・既存資産との整合 |
| :--- | :--- | :--- |
| **① ブラウザ** | **Google Chrome Stable（`.deb`・非 Snap）** | `/etc/opt/chrome/policies/managed/cleangate-kiosk.json` による厳格な強制ポリシー適用と、`snap-confine` 権限昇格脆弱性（CVE-2026-8933 等）の影響面回避を両立する。 |
| **② USB 制御** | **USBGuard 承認済みデータ交換 USB ホワイトリスト** | `VID:PID` ＋ 固有シリアル ＋ マスストレージ限定（`08:06:50` / USB 3.0 UASP `08:06:62`）の登録済み USB のみ許可し、未登録ストレージを `block`（マウント遮断しつつ新規登録可）、BadUSB（未登録 HID）・USB-NIC・不要な内蔵カメラ／Bluetooth を即時 `reject` する。 |
| **③ ルート FS 保護** | **OverlayFS 不採用 ＋ 所有権分離 ＋ systemd 厳格隔離** | 監査ログ DB・育成辞書 DB の永続書込とオフライン保守の確実性を優先し、`/opt/ai-cleangate`（`root:root` 読み取り専用）と `/var/lib/cleangate/DATA`（`streamlit-svc:streamlit-svc 0700` RW）の所有権分離＋`ProtectSystem=strict` で改ざん耐性を確保する。 |
| **④ 特権操作分離** | **専用ローカル特権ヘルパーデーモン `cleangate-privd`** | Unix ソケット（`/run/cleangate-privd/control.sock`）とカーネル検証 `SO_PEERCRED`（`UID == streamlit-svc` 限定）により、`cleangate-app.service` の `NoNewPrivileges=yes` を完全維持したまま 5 操作（時刻校正・USB 安全取外し・電源制御・保守モード切替・起動鍵 USB 接続確認）を提供する。 |
| **⑤ 適用対象** | **既存評価機移行 ＆ 外販納品標準の両対応スクリプト化** | 既存評価機（Ubuntu Desktop `26.04.1 LTS` / `iiyama NS70MU`）からの非破壊移行と、新規外販機への再現可能な標準構築を単一スクリプト群（`scripts/kiosk/`）で両立する。 |

### 1.1 既存セキュリティ資産の 100% 非破壊継承

- **LUKS2 フルディスク暗号化 ＆ 起動鍵 USB**: 持ち出し可能ノート PC 前提のため **TPM 2.0 自動復号は引き続き不採用** とする。既存の起動鍵 USB（`ext4` / `LABEL=CG_BOOTKEY`、正鍵スロット 1・予備スロット 2、スロット 0 手動パスフレーズ永久保護、未挿し時 8 秒フォールバック、`UDISKS_IGNORE=1`）をそのまま維持する。
- **物理・カーネル通信遮断**: 既存の [cleangate-airgap.sh](../scripts/cleangate-airgap.sh)（全 21 通信モジュール blacklist・`rfkill`・ネットワーク／自動更新サービスマスク）を継承し、`dracut` / `update-initramfs` 両対応および `nftables` 連動へ拡張する。
- **ハードウェア固有対策**: 評価機のタッチパッド恒久復旧ユニット（`reload-touchpad.service`）および第 2 段階ベンチマーク資産（`ollama.service`）を既定では非破壊維持する（外販機納品時のみ `--disable-ollama` で停止選択可）。
- **アプリ層セキュリティ**: 個人 PIN（4〜6 桁・必須固定）、無操作自動ロック（既定 3 分）、手動修正ドラフト保護、追記専用ハッシュチェーン監査ログ、用途別 2DB、オフライン時刻防衛、暗号化 BCP バックアップを 100% 維持する。

---

## 2. 評価機ベースライン実測値（`【確認済み】`）

評価機事前調査レポート（[kiosk_prep_auto_20270101_113823.md](../docs/KIOSK_PREP_REPORT/kiosk_prep_auto_20270101_113823.md)）に基づく確定環境情報：

| 区分 | 実測値（`【確認済み】`） | 設計への反映 |
| :--- | :--- | :--- |
| **OS / Kernel** | Ubuntu Desktop `26.04.1 LTS` (`resolute`) / Kernel `7.0.0-56-generic`（`dracut`・`update-initramfs` 有） | `dracut` 優先・有効カーネル限定再生成を標準化 |
| **systemd** | `systemd 259`（AppArmor / Seccomp / BPF / Audit 有効） | cgroup v2 サンドボックス完全活用 |
| **Python / Streamlit** | Python `3.14.4` / Streamlit `1.68.0` / RAM `30Gi`（空き `28Gi`）・Swap `8.0Gi` | `MemoryMax=6G`・`CPUQuota=85%`・`TasksMax=256` で十分な余裕を確保 |
| **導入済みキオスク関連パッケージ** | `gnome-shell` / `gnome-session-bin`（Ubuntu 標準同梱）、`usbguard` (`1.1.4+ds-2`), `nftables` (`1.1.6-1`), `auditd` (`1:4.1.2-1ubuntu0.1`), `lynis` (`3.1.6-1`), `udisks2` (`2.10.91-1ubuntu2.1`), `google-chrome-stable` (`159.0.8154.112-1`), `ibus` (`1.5.34~rc2`), `ibus-mozc` (`2.29.5160`), `dconf-cli`, `zenity`, `exfatprogs`（※初期準備時は `gnome-kiosk` / `gnome-kiosk-script-session` も導入済みだが、v1.36 以降は `setup-kiosk-all.sh preflight` 必須対象から外れ `gnome-shell` / `gnome-session-bin` を必須化） | 評価機は追加オンライン接続なしで Phase 3 セットアップを実行可能 |
| **Wayland セッション定義** | `/usr/share/wayland-sessions/` に `gnome-kiosk-script-wayland.desktop` / `ubuntu.desktop`（`/usr/share/xsessions/` は空）、`/usr/lib/systemd/user/org.gnome.Shell@.service`（GNOME 50 テンプレート）存在 | `cleangate` = `cleangate-kiosk`（`ubuntu` 基盤のロックダウン済み GNOME Shell 50）、`cg-admin` = `ubuntu` に確定 |
| **現行過剰権限（要解消）** | `cleangate` (uid 1000) が `sudo`, `lxd`, `adm`, `cdrom`, `dip`, `plugdev`, `lpadmin`, `ollama` に所属 | `cg-admin` 実ログイン確認後（Stage 2）に一括剥奪 |
| **不要リスニングサービス** | `avahi-daemon` (`*:5353`), `cupsd` (`127.0.0.1:631`), `chronyd` (`127.0.0.1:323`) | `setup-os-hardening.sh` で停止・無効化（`ollama` は既定維持） |
| **USB 実構成** | 内蔵キーボード（PS/2）・タッチパッド（I2C）は USB 外。USB バス上はルートハブ 4 基（`1d6b:0002`×2, `1d6b:0003`×2）、内蔵カメラ `04f2:b6fb`（`via-port "3-7"`）、内蔵 BT `8087:0026`（`via-port "3-10"`）、データ交換 USB `1307:0165`（`serial="ec11c8e1f085d6"`, `08:06:50` 単一） | 内蔵カメラ・BT を明示 `reject`、データ交換 USB のみ固有シリアル＋`equals { 08:06:50 }` で許可 |

---

## 3. 5 層多層防御アーキテクチャ ＆ 3 ユーザー権限分離

### 3.1 3 アカウント役割・権限分離マトリクス

| OS アカウント | 種別 | セッション | 所属グループ | 許可範囲 | 禁止範囲 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`cg-admin`** | 保守管理者 | `ubuntu`（Wayland） | `cg-admin`, `sudo`, `adm` | オフライン更新・USBGuard 台帳登録・GRUB/監査確認・保守モード解除 | 日常の匿名化業務利用（パスワード封印管理） |
| **`cleangate`** | キオスク表示専用 | `cleangate-kiosk`（ロックダウン済み GNOME Shell 50） | `cleangate` のみ | Google Chrome（`--kiosk`）と IBus の実行のみ | `sudo`・`lxd`・その他特権グループ全剥奪。`/var/lib/cleangate/DATA`・`/run/cleangate-usb`・`cleangate-privd` ソケットへの直接アクセス不可 |
| **`streamlit-svc`** | アプリ実行専用 | `/usr/sbin/nologin` | `streamlit-svc` のみ | `/opt/ai-cleangate` 読取、`/var/lib/cleangate/DATA` RW、`/run/cleangate-usb/*` RW、`cleangate-privd` ソケット通信、`127.0.0.1:8501` 待受 | 対話ログイン、アプリコード書換、外部通信、`sudo` / `setuid` 昇格（`NoNewPrivileges=yes`） |

### 3.2 ファイルシステム所有権・パーミッション設計

| パス | 所有者:グループ | 権限 | 用途 |
| :--- | :--- | :---: | :--- |
| `/opt/ai-cleangate/` | `root:root` | `0755`（内部ファイル `0644` / 実行可 `0755`） | アプリ本体・`.venv`・`config/`・`scripts/`（`streamlit-svc`・`cleangate` からは読み取り専用） |
| `/var/lib/cleangate/` ＋ `reports/`・`backups/` | `root:streamlit-svc` / `root:root` | `0750` / `0700` | アプリデータ親ディレクトリおよび監査・IME 診断レポート保存領域（`reports/`）・退避領域（`backups/`） |
| `/var/lib/cleangate/DATA/` | `streamlit-svc:streamlit-svc` | `0700` | 業務一時領域 5 フォルダ ＋ 永続 2DB（`db/audit.db`, `db/dictionary.db`）。`cleangate` からは閲覧・改ざん不可 |
| `/run/cleangate-usb/` | `root:streamlit-svc` | `0750` | 承認済みデータ交換 USB 自動マウント親ディレクトリ（`cleangate` からラベル含め完全不可視。配下各 USB は `exfat`/`vfat`/`ntfs` 限定で `uid=streamlit-svc,gid=streamlit-svc,fmask=0077,dmask=0077,noexec,nosuid,nodev`）。関連配備：`/etc/tmpfiles.d/cleangate-kiosk.conf`・`/usr/local/sbin/cleangate-usb-mount`・`/etc/systemd/system/cleangate-usb-mount@.service`・`/etc/udev/rules.d/98-cleangate-usb-automount.rules` |
| `/run/cleangate-privd/control.sock` | `root:streamlit-svc` | `0660` | 特権ヘルパーデーモン通信用 Unix ソケット |
| `/etc/cleangate/` | `root:root` | `0700` | 起動鍵台帳・USBGuard ホワイトリスト台帳（`usb-whitelist.json`：`internal_hids` 永続化含む）・初期設定バックアップ |
| `/etc/grub.d/40_custom`・`41_cleangate_maintenance`・`/boot/grub/grub.cfg` | `root:root` | `0700` / `0755` / `0600` | GRUB2 PBKDF2 管理者認証・保守非常口エントリーおよび生成済み設定ファイル |
| `/usr/local/sbin/cleangate-{usb,usbguard,ime-test,enter-maintenance,exit-maintenance}` ＋ `/run/cleangate-maintenance-mode` | `root:root` | `0755` / `0644` | 保守管理者用 USB 管理・USBGuard 台帳・IME 1 語診断・保守モード入退出コマンド群および保守中マーカー |
| `/usr/local/libexec/cleangate-kiosk/{start-session.sh,session.sh}` ＋ `/usr/share/wayland-sessions/cleangate-kiosk.desktop` | `root:root` | `0755` / `0644` | キオスクセッション起動ラッパーおよび Chrome 監視起動スクリプト（`/usr/share/gnome-session/sessions/cleangate-kiosk.session`・`/etc/systemd/user/gnome-session@cleangate-kiosk.target.d/session.conf`・`/etc/systemd/user/org.gnome.Shell@cleangate-kiosk.service.d/dconf.conf`・`/etc/systemd/user/cleangate-kiosk-app.service`［`root:root 0644`］経由で起動し、`cleangate` によるリネーム置換・改ざんを根本遮断。`/home/cleangate/.config/systemd/user/` の不正上書き 12 パスも自動掃除・監査対象化） |
| `/usr/share/gnome-shell/modes/cleangate-kiosk.json` | `root:root` | `0644` | GNOME Shell 50 専用キオスクモード定義（`hasOverview=false`, `hasRunDialog=false`, `hasWorkspaces=false`, `hasNotifications=false`, `hasWmMenus=false`, `allowExtensions=false`, `allowSettings=false`, `allowScreencast=false`, `showWelcomeDialog=false`, `components=[]`, `panel={left:[], center:[], right:["keyboard"]}`。付随 GUI ツール `mozc_tool` / `gkbd-keyboard-display` は `root:sudo 0750` 制限で `cleangate` 実行不可化） |
| `/etc/dconf/profile/cleangate-kiosk` ＋ `/etc/dconf/db/cleangate-kiosk{.d/,}` ＋ `/etc/systemd/user-environment-generators/90-cleangate-kiosk-dconf.sh` | `root:root` | `0644` / `0755` | `cleangate` ユーザー専用の強制 `dconf` ロックダウンおよびコンパイル済み DB（端末・ログアウト・ユーザー切替・拡張機能・ホットコーナー・通知・ショートカット全遮断＋`[('ibus', 'mozc-jp'), ('xkb', 'jp')]` 2 件構成固定。`cg-admin` の通常保守環境へは一切影響しない） |
| `/run/user/<cleangate_uid>/cleangate-chrome-profile` ＋ `/home/cleangate/.cache/cleangate-ime-runtime.log` | `cleangate:cleangate` | `0700` / `0600` | Chrome 一時プロファイル（起動毎に初期化、tmpfs 上で揮発）および PII 非含有 IME ランタイム環境診断記録 |

### 3.3 5 層防御マッピング

1. **第 1 層（物理・ファームウェア・ブート）**: UEFI/BIOS 管理者パスワード・USB 起動禁止・Secure Boot（導入時手動設定）、LUKS2＋起動鍵 USB（スロット 0 永久保護）、GRUB2 PBKDF2 パスワード保護（通常起動のみ `--unrestricted`＋認証付き保守非常口エントリー `41_cleangate_maintenance`）。
2. **第 2 層（OS・カーネル・USB・通信隔離）**: `cleangate-airgap`（全 21 通信モジュール blacklist）、`nftables`（`lo` のみ許可・他すべて `drop`）、`USBGuard`（`/etc/usbguard/usbguard-daemon.conf` `0600`：`ImplicitPolicyTarget=block`・`AuditBackend=LinuxAudit`、承認済みデータ交換 USB ホワイトリスト＋内蔵カメラ/Bluetooth 3 クラス `0e:01:00`/`0e:02:00`/`e0:01:01` 明示 `reject`＋BadUSB HID/USB-NIC［RNDIS 含む］4 クラス `03:01:01`/`03:01:02`/`02:06:00`/`e0:01:03` 即時 `reject`・未登録マスストレージ `block`・OEM 内蔵 HID の `internal_hids` 永続化）、`sysctl`（`kernel.sysrq=0`, `dmesg_restrict=1`, `kptr_restrict=2`, `yama.ptrace_scope=2`, `fs.protected_hardlinks=1`, `fs.protected_symlinks=1`）、`logind`（`NAutoVTs=0`, `ReserveVT=0`, `HandlePowerKey=ignore`, `HandlePowerKeyLongPress=poweroff`, `HandleRebootKey/SuspendKey/HibernateKey=ignore`, `HandleLidSwitch=suspend`, `HandleLidSwitchExternalPower=suspend`）、不要サービス 7 ユニット（`avahi-daemon.service`/`.socket`, `cups.service`/`.socket`, `cups-browsed.service`, `chrony.service`, `systemd-timesyncd.service`）停止、`auditd` 16 重要パス監視（`90-cleangate-kiosk.rules`、`setup-os-hardening.sh sync-audit` で単体同期可）。
3. **第 3 層（Wayland コンポジタ）**: ロックダウン済み GNOME Shell 50 Wayland キオスクセッション（`cleangate-kiosk`：評価機実機検証で `gnome-kiosk 50` の IME 制約［Wayland 経路全不可・X11 経路先頭 1 文字残存］を確認し、`gnome-shell 50` での Chrome Wayland/GTK3 日本語入力正常動作を実証したうえで移行）、カスタムモード JSON による Overview・Run ダイアログ・ワークスペース・拡張機能（Ubuntu Dock / Desktop Icons 等）・トップバー操作の全排除（`panel.right=["keyboard"]` のみ保持し `IBusManager` を維持）、GDM3 自動ログイン（`cleangate`）、共通 `dconf` ロック（VT 切替 `switch-to-session-1..12`・a11y 無効化）＋ `cleangate` 専用 `dconf` プロファイル（`disable-command-line=true`, `terminal=[]`, `logout=[]`, `enable-hot-corners=false`, `show-banners=false`, WM/Shell ショートカット全遮断、`cg-admin` 非影響）、Chrome 監視ループ（`--password-store=basic` による Keyring ダイアログ抑止＋`--ozone-platform=wayland --gtk-version=3 --enable-wayland-ime`＋`--no-first-run --no-default-browser-check --disable-session-crashed-bubble --disable-infobars --disable-translate --disable-features=TranslateUI` による Chrome 159 日本語入力・誤ダイアログ抑止両立）＋揮発プロファイル毎回初期化＋IBus/Mozc（実機 A/B テストで必須実証した `[('ibus', 'mozc-jp'), ('xkb', 'jp')]` 2 件構成・`mozc-jp` 先頭固定）。
4. **第 4 層（ブラウザ強制ポリシー）**: `/etc/opt/chrome/policies/managed/cleangate-kiosk.json` による単一 JSON 一元統制（全 34 キー：`DeveloperToolsAvailability=2`, `DownloadRestrictions=3`, `PrintingEnabled=false`, `AllowFileSelectionDialogs=false`, `IncognitoModeAvailability=1`, `BrowserGuestModeEnabled=false`, `BrowserSignin=0`, `RestoreOnStartup=4`, `NewTabPageLocation="http://127.0.0.1:8501"`, `HomepageLocation="http://127.0.0.1:8501"`, `URLBlocklist=["*","chrome://*","file://*","view-source:*","javascript:*"]`, `URLAllowlist=["http://127.0.0.1:8501","ws://127.0.0.1:8501"]`, パスワード保存・履歴・翻訳・サジェスト・通知・WebUSB/BT/カメラ/マイク全無効）。
5. **第 5 層（アプリ・プロセス隔離・特権分離）**: `.streamlit/config.toml`（`127.0.0.1:8501` 限定、`headless=true`, `runOnSave=false`, `maxUploadSize=1`, `disconnectedSessionTTL=30`, `enableXsrfProtection=true`, `showErrorDetails="none"`, `toolbarMode="minimal"`）、`cleangate-app.service`（`User=streamlit-svc`, `NoNewPrivileges=yes`, `ProtectSystem=strict`, `ReadOnlyPaths=/opt/ai-cleangate`, `ReadWritePaths=/var/lib/cleangate/DATA -/run/cleangate-usb`, `ProtectHome=yes`, `PrivateTmp=yes`, `PrivateDevices=yes`, `CapabilityBoundingSet=`, `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`, `SystemCallFilter=@system-service`, `SystemCallErrorNumber=EPERM`, `MemoryDenyWriteExecute=yes`, `MemoryMax=6G`, `CPUQuota=85%`, `TasksMax=256`、環境変数 7 種 `HOME`/`XDG_*`/`PYTHONUTF8`/`CLEANGATE_DATA_DIR`/`CLEANGATE_USB_MOUNT_BASE`/`CLEANGATE_PRIVD_SOCKET`）、および特権分離デーモン `cleangate-privd`。

---

## 4. ローカル特権ヘルパーデーモン（`cleangate-privd`）仕様

### 4.1 認証・プロトコル・ユニット制約
- **配置先**: `/usr/local/libexec/cleangate-privd/cleangate-privd.py`（Python 3 標準ライブラリのみ、外部依存ゼロ）
- **ソケット**: `/run/cleangate-privd/control.sock`（`root:streamlit-svc`, `0660`）
- **systemd ユニット設計制約（`cleangate-privd.service`）**: `User=root`, `Group=streamlit-svc`, `RuntimeDirectory=cleangate-privd` (`0750`), `UMask=0007`, `RestrictAddressFamilies=AF_UNIX AF_NETLINK`, `NoNewPrivileges=no`。なお、`eject_usb` の `umount` をホスト側 Mount Namespace へ伝播させるため、`ProtectHome` / `PrivateTmp`（`MS_SLAVE` 隔離を伴う設定）は**意図的に設定しない**。
- **呼び出し元検証**: すべての接続に対し `getsockopt(SOL_SOCKET, SO_PEERCRED)` でピア `(pid, uid, gid)` を取得し、`uid == getpwnam("streamlit-svc").pw_uid` 以外は即時拒否する。
- **フレーム制約**: UTF-8 JSON 1 行（改行 `\n` 終端）、デーモン受信最大 `1024` バイト・受信タイムアウト `5.0` 秒。シェル実行（`shell=True`）は一切禁止し、固定コマンド配列のみ実行する。

### 4.2 許可操作（5 操作固定）

| `action` | 必須パラメータ | 検証・実行内容 | 対応監査ログ |
| :--- | :--- | :--- | :--- |
| `set_time` | `target_time` (`YYYY-MM-DD HH:MM:SS`) | 形式＋暦実在性（2020〜2099 年）検証後、`/usr/local/sbin/cleangate-set-time`（または `timedatectl set-time` + `hwclock --systohc`）を実行 | `TIME_ADJUST` |
| `eject_usb` | `mount_path` (`/run/cleangate-usb/<LABEL>`) | シンボリックリンク解決後パスが `/run/cleangate-usb` 直下 1 階層かつ `/proc/mounts` 実マウントであることを検証。`sync` → `umount` → `/run/cleangate-usb/.state/<dev>.path` 削除＆`systemctl stop cleangate-usb-mount@<dev>.service` → ブロックデバイス `udisksctl power-off`（ベストエフォート）→ 空ディレクトリ削除 | `USB_EJECT` |
| `power` | `mode` (`"poweroff"` \| `"reboot"`) | 先に応答 JSON を返却し、`1.0` 秒後に `systemctl poweroff` または `systemctl reboot` を実行 | `SYSTEM_POWEROFF` / `SYSTEM_REBOOT` |
| `enter_maintenance` | なし（※アプリ側で管理者 PIN 再認証＋DB 実ロール検証＋2 段階確認必須） | 先に応答 JSON を返却し、`1.0` 秒後に `/usr/local/sbin/cleangate-enter-maintenance` を実行（GDM 自動ログイン一時 OFF ＋ マーカー `/run/cleangate-maintenance-mode` 作成 ＋ `cleangate` セッション終了 → GDM ログイン画面停止） | `MAINTENANCE_MODE_ENTER` |
| `check_bootkey_status` | なし（読み取り専用・無副作用） | `/etc/cleangate/bootkey-slots.json` の active 登録シリアルと `/sys/bus/usb/devices/*/serial`（USBGuard `block` 下でも検出可能）および `/dev/disk/by-label/CG_BOOTKEY` を照合し、起動鍵 USB 挿入有無・種別・メモのみを返却（シリアル番号は非露出）。アプリ起動時に挿入継続を検知した場合は抜去保管ポップアップを表示し、閉鎖後も挿入継続中であれば上部に常時警告帯を保持する | なし（読取専用） |

### 4.3 アプリクライアント（`src/priv_helper.py`）および UI 導線仕様
- **通信制約・フォールバック**: ソケットパスは引数 ＞ 環境変数 `CLEANGATE_PRIVD_SOCKET` ＞ `/run/cleangate-privd/control.sock` の順で解決し、クライアント側既定タイムアウト **`10.0` 秒**（`request_bootkey_status` のみ **`2.0` 秒**）・応答読取上限 **`4096` バイト**とする。非 Linux・ソケット不在・権限不足・異常応答時は例外を送出せず安全にフォールバックする（`request_bootkey_status` は `BootkeyStatus(inserted=False, available=False)` を返却）。
- **未ログイン画面操作と監査記録**: トップバー右端の「⏻ 電源」ポップオーバー（2 段階確認モーダル付き）は未ログイン／初回セットアップ画面からも操作でき、未ログイン時は `operator_id="SYSTEM"`, `operator_name="未ログイン画面"`, `operator_role="system"` として `SYSTEM_POWEROFF` / `SYSTEM_REBOOT` を監査記録する（`USB_EJECT` も同様に未ログイン呼出を許容）。
- **UI 配置・モーダル優先制御**: 「⏏️ USB を安全に取り外す」ボタンは ①初期／追加の USB ファイル選択画面右上、②USB 接続・未処理ファイルなし画面、③保存完了画面の 3 か所に配置（複数 USB 時はマウント別ボタン表示）。モーダル優先順は **電源確認 ＞ 起動鍵抜去 ＞ 設定／ヘルプ** とし、起動鍵抜去ポップアップを閉じた後も未抜去なら上部警告帯（`render_bootkey_reminder_bar`）で「✅ 抜いたことを確認」再判定を提供する。

---

## 5. CIS Benchmark 例外統制マトリクス（補償コントロール）

キオスク端末の業務要件と CIS Ubuntu Benchmark の一般サーバー要件が衝突する項目について、以下を正式な承認済み例外と補償コントロールとして定義する。

| 統制領域 | 一般基準との差分（例外内容） | 業務上の必須理由 | 補償コントロール |
| :--- | :--- | :--- | :--- |
| **GDM3 自動ログイン** | `AutomaticLoginEnable=true` (`cleangate`) | 現場利用者が OS パスワードを意識せず 3 秒で業務開始するため | 起動鍵 USB（LUKS2 物理鍵）＋ アプリ個人 PIN（4〜6 桁・5 回失敗 60 秒ロック）＋ 無操作 3 分自動ロック ＋ `cleangate` 権限全剥奪 |
| **USB ストレージ許可** | `usb-storage` を完全無効化せず USBGuard ホワイトリスト許可 | 物理オフライン環境における業務データ・監査ログ・BCP バックアップの唯一のデータ受渡経路 | `VID:PID` ＋ 固有シリアル ＋ 純粋マスストレージ限定（`08:06:50` / USB 3.0 UASP `08:06:62`、`equals` 厳密集合一致）、`/run/cleangate-usb`（`0750 root:streamlit-svc`）配下へ `noexec,nosuid,nodev,uid=streamlit-svc,fmask=0077,dmask=0077` 専用マウント |
| **NTP 時刻同期停止** | `chrony` / `systemd-timesyncd` を無効化 | 物理オフライン（外部通信完全遮断）の絶対要件 | オフライン時刻異常検知（巻戻し・30 日未来飛び・リリース下限）＋ 30 日点検リマインド ＋ 管理者 PIN 再認証付き `TIME_ADJUST` ＋ 5 年電池予防交換 |
| **OverlayFS 不採用** | ルート FS を読み取り専用 OverlayFS 化しない | 追記専用 SQLite 監査ログ・育成辞書 DB の永続書込とオフライン保守確実性の両立 | `/opt/ai-cleangate` の `root:root` RO 分離 ＋ `ProtectSystem=strict` ＋ `NoNewPrivileges=yes` ＋ `auditd` 改ざん監視 ＋ 定期 BCP バックアップ |
| **OS スリープ復帰ロック抑止** | `lock-enabled=false` / `ubuntu-lock-on-suspend=false` | 日中フタ閉め復帰時の二重認証による形骸化防止 | アプリ側無操作自動ロック（既定 3 分）＋ 起動鍵 USB（電源断／盗難時ディスク暗号化） |

---

## 6. オフライン保守・USB 登録・緊急復旧フロー

### 6.1 通常保守（キオスク UI からの保守モード切替）
1. 管理者が AI CleanGate の「⚙️ 設定」→「詳細オプション」→「🔧 保守モードへ切替」を開き、確認チェック＋管理者 PIN 再認証で実行する（`MAINTENANCE_MODE_ENTER` が監査ログへ記録される）。
2. `cleangate-privd` が GDM3 自動ログインを一時 OFF にして `cleangate` セッションを終了し、GDM ログイン画面で停止する。
3. 保守管理者が `cg-admin` でログインし、システム／更新用 USB を使う場合は `sudo cleangate-usb mount`（未登録 USB は今回限りの一時許可で `/run/cleangate-usb/<LABEL>` へ安全マウント）を実行する。続いてオフラインコード更新（`sudo bash /opt/ai-cleangate/cleangate-install.sh`）、USBGuard ホワイトリスト登録（`sudo cleangate-usbguard enroll`）、監査（`sudo bash /opt/ai-cleangate/scripts/kiosk/audit-kiosk.sh`）等を実施する。
4. USB（データ交換用・システム更新用）を取り外す際は、ダーティビット残存・活線抜去を防ぐため、端末のカレントディレクトリを USB 外へ戻した上で必ず `cd ~ && sudo cleangate-usb umount`（`sync` → 同期 `umount` → 電源断 → 一時許可の自動再ブロック）を実行してから引き抜く。
5. 作業完了後、`sudo cleangate-exit-maintenance` を実行して GDM3 自動ログイン（`cleangate`）を復元し、再起動してキオスク通常稼働へ戻す。

### 6.2 `cg-admin` 保守管理者専用：USB（データ交換用・システム更新用）のマウント・安全取外し運用
- **実行主体**: 保守管理者アカウント **`cg-admin`** 専用（`sudo` 必須。キオスク利用者 `cleangate` からは実行不可）。
- **標準ツール（`/usr/local/sbin/cleangate-usb` / 実装: [scripts/kiosk/cleangate-usb.sh](../scripts/kiosk/cleangate-usb.sh)）**:
  - **マウント**: `sudo cleangate-usb mount [--id <番号>] [--dev <sda1>] [--non-interactive]` — USBGuard で `block` 中の未登録 USB を今回限り一時許可（`usbguard allow-device`）し、`/run/cleangate-usb/<LABEL>` へ `noexec,nosuid,nodev` で安全マウントする（`UPDATE/cleangate-install.sh` 検出時は実行コマンドも案内）。マウント不成立時は即座に `usbguard block-device` ＆一時許可台帳（`/run/cleangate-usb.state` `0600`）削除へ自動ロールバックする。
  - **状態確認**: `sudo cleangate-usb status` — マウント状況・未マウント USB・USBGuard の純粋マスストレージ状態（一時許可／承認済み／ブロック）を一覧表示する（非 root 時はマウント／未マウント状態のみ表示）。
  - **安全取外し**: `cd ~ && sudo cleangate-usb umount [<対象パス|ラベル|デバイス>] [--all] [--keep-allow] [--non-interactive]`（別名 `unmount` も受理）— `sync` → 同期 `umount`（ダーティビット解除、`umount -l` 不使用）→ `/run/cleangate-usb/.state/<dev>.path` 削除＆`systemctl stop cleangate-usb-mount@<dev>.service` → `udisksctl power-off`（パーティションなし USB 対応）→ 一時許可していた USBGuard デバイスの自動再ブロック（`block-device`）を一括実行する（承認済みデータ交換用 USB の恒久許可ルールは維持したまま安全解除のみ実施）。
- **内蔵安全ガードレール**:
  - 引用符内リテラルを分離する構造パーサにより、製品名偽装（`name "Fake with-interface 08:06:50"` 等）を含む BadUSB（HID 併設）・USB-NIC・内蔵カメラ／Bluetooth を厳格拒否し、純粋マスストレージ（`08:06:50` / `08:06:62`）のみ対象とする。
  - 起動鍵 USB（`LABEL=CG_BOOTKEY` および `/etc/cleangate/bootkey-slots.json` 登録シリアル）および内蔵ディスク（`ID_BUS=usb` 検証）を 3 重防御で完全除外する。
  - 複数 USB 同時接続時も `VID:PID`・`serial`・`via-port`（物理ポート）の 3 点照合により、マウント継続中の別 USB（シリアル空 USB 含む）の誤ブロックおよび ID 再利用による承認済み USB 誤ブロックを防止する。
- **初回／未導入時の手動フォールバック手順（旧環境移行）**:
  - v1.28 以前は専用ツール未存在、v1.29〜v1.33 は旧名 `cleangate-sysusb` で配備されていた（v1.34 以降の `cleangate-install.sh` / `setup-usb-automount.sh` / `cleangate-usb` は旧 `/run/cleangate-sysusb.state` を自動移行しつつ旧 `cleangate-sysusb` 残骸を自動削除する）。
  - `cleangate-usb` 未配置の旧環境では、`sudo usbguard list-devices` で `block` かつ `with-interface 08:06:50`（または `08:06:62`）かつ **起動鍵 USB 以外の行** を特定し、`sudo usbguard allow-device <番号>`（`--permanent` なし＝再起動で自動失効）を実行して `mount | grep cleangate-usb` でマウント先を確認する。
  - ※起動鍵 USB の `block` 行は **絶対に許可しない**（迷う場合は正鍵 USB を先に抜いてから確認する）。
- **ダーティビット防止規律**:
  - キオスク構成では `UDISKS_IGNORE="1"` により GNOME 画面に USB アイコンが表示されないため、裏側で `/run/cleangate-usb/` にマウントされたまま抜去・強制再起動すると exFAT / FAT32 のダーティビットが残り Windows 側で「スキャンして修復しますか？」と警告される。USB を抜く前および再起動前には、必ず `cd ~ && sudo cleangate-usb umount`（または `sync && sudo umount /run/cleangate-usb/<USB名>`）を実行する。

### 6.3 統合セットアップ・緊急復旧（アプリ・GUI 不起動時）
1. 起動時 GRUB メニューで **「AI CleanGate Maintenance Console (cg-admin)」** を選択し、GRUB 管理者（`cg-admin`）パスワードで認証して `multi-user.target`（CUI 保守コンソール）へ入る。
2. 必要に応じ `sudo cleangate-usbguard emergency-disable`（未登録キーボード等が必要な場合）または `sudo bash /opt/ai-cleangate/scripts/kiosk/setup-kiosk-all.sh rollback` で通常デスクトップ構成へ切り戻す。
   - **重要（`rollback` 時の GRUB2 残置）**: `setup-kiosk-all.sh rollback` は USBGuard・OS 堅牢化・キオスクセッション・Chrome ポリシー・サービス・USB 自動マウントを逆順解除するが、**GRUB2 パスワード保護は意図的に残置する**。GRUB2 保護も解除する場合は別途 `sudo bash /opt/ai-cleangate/scripts/kiosk/setup-grub-lock.sh disable` を実行する。
3. **統合セットアップ（`setup-kiosk-all.sh`）のサブコマンド・オプション・ログ出力**:
   - サブコマンド：`preflight` / `install`（8 ステップ）/ `finalize-lockdown`（4 ステップ）/ `status` / `rollback`
   - オプション：`--source-dir`, `--skip-grub`, `--skip-usbguard`, `--allow-internal-hid`, `--disable-ollama`, `--skip-cleanup`, `--usb-dir`, `--yes`
   - 実行ログ：`/var/log/cleangate-kiosk-setup/kiosk_setup_<TS>.log`（`0700`）へ記録し、終了時に接続中 USB の `KIOSK_SETUP_REPORT/` へ自動コピーする。

### 6.4 保守診断・台帳管理・定量監査ツール群
- **USBGuard ホワイトリスト管理（`/usr/local/sbin/cleangate-usbguard`）**: `enroll [--label] [--non-interactive]` / `revoke <SERIAL>` / `list` / `rebuild [--dry-run] [--allow-internal-hid]` / `status` / `emergency-disable` の全 6 サブコマンドを提供する。
- **日本語入力 1 語診断・切替テスト（`/usr/local/sbin/cleangate-ime-test` / 実装：[scripts/kiosk/test-kiosk-ime.sh](../scripts/kiosk/test-kiosk-ime.sh)）**:
  - `sudo cleangate-ime-test diag [--usb-dir <path>]`：直前のキオスク起動ログ・AccountsService・`session.sh`・`cleangate-kiosk.json`・`cleangate-ime-runtime.log`・`cleangate`/`cg-admin` 実効 `gsettings`・`journalctl`・`gdm` ログを一括収集し、`/var/lib/cleangate/reports/cleangate-ime-diag.txt`（`0600`）および接続中 USB の **`KIOSK_IME_REPORT/cleangate-ime-diag.txt`** へ自動保存（`CG_BOOTKEY` 除外）＋1 画面要約表示を行う。
  - 切り分け適用：`s1`〜`s5`（GNOME Shell 50 切り分け：`shell-base-mode`, `shell-unlock-is`, `shell-dual-sources`, `shell-no-kiosk-flag`, `shell-hardened-unlock`）および `p1`〜`p8`（従来 Chrome/IBus 連携パターン）、原本復元 `restore`（`/etc/cleangate/backups/*.ime-test.orig` 復元。正規 `setup-gnome-kiosk.sh enable` 実行時は先祖返り防止のため退避ファイルを自動削除）、非 root ドライラン `render <mode>`。
- **5 層自動定量監査（[scripts/kiosk/audit-kiosk.sh](../scripts/kiosk/audit-kiosk.sh)）**:
  - オプション：`--with-lynis`, `--usb-dir <path>`, `--report-dir <path>`（既定 `/var/lib/cleangate/reports`）。
  - 5 層計 **28 項目**（L1 Boot 4 件・L2 OS/USB/権限 14 件・L3 Wayland/dconf/改ざん防止 6 件・L4 Chrome ポリシー 1 件・L5 Privd/App/Security Score 3 件）＋`ss -tulpn`＋任意 Lynis を検査し、`kiosk_audit_<TS>.md`・`kiosk_audit_latest.md` および接続中 USB の **`KIOSK_AUDIT_REPORT/`** へ自動保存する。`FAIL > 0` 時は終了コード **`2`** を返す。

---

## 7. M1〜M5 スキルモジュール ＆ 成果物対応表

| モジュール | 責務 | 実装成果物 |
| :--- | :--- | :--- |
| **M1. Architecture & Threat Selector** | 5 層設計・脅威モデル・例外統制 | [specs/kiosk_spec.md](kiosk_spec.md) |
| **M2. OS & Hardware Hardening** | 3 ユーザー分離・GRUB・USBGuard・カーネル/VT/dconf/nftables/auditd・USB 自動マウント・保守 USB 管理 | `scripts/kiosk/setup-kiosk-accounts.sh`, `setup-grub-lock.sh`, `setup-usbguard.sh`, `cleangate-usbguard.sh`, `setup-os-hardening.sh`, `setup-usb-automount.sh`, `cleangate-usb.sh`, `scripts/cleangate-airgap.sh` |
| **M3. Display & Browser Lockdown** | ロックダウン済み GNOME Shell 50 Wayland（`cleangate-kiosk`）・Chrome マネージドポリシー・保守入退出・IME 診断テスト | `scripts/kiosk/setup-gnome-kiosk.sh`, `setup-chrome-policy.sh`, `test-kiosk-ime.sh` |
| **M4. Streamlit Secure Runtime & Privd** | 本番 `config.toml`・systemd サンドボックス・`cleangate-privd`・アプリ UI 統合 | `.streamlit/config.toml`, `scripts/kiosk/cleangate-privd.py`, `cleangate-privd.service`, `cleangate-app.service`, `setup-kiosk-services.sh`, `src/priv_helper.py`, `src/config.py`, `src/clock_guard.py`, `src/ui/` |
| **M5. Audit, Escape Pentest & Lifecycle** | 評価機事前準備・統合セットアップ・不要掃除・自動定量監査・7 領域脱出テスト・ロールバック | `scripts/kiosk-prep-eval.sh`, `scripts/kiosk/setup-kiosk-all.sh`, `cleanup-legacy-eval.sh`, `audit-kiosk.sh`, `cleangate-install.sh`, [docs/kiosk_pentest_checklist.md](../docs/kiosk_pentest_checklist.md) |

---

## 8. Phase 4 実機検証ゲート（進捗状況）

Ubuntu Desktop `26.04.1 LTS` 評価機実機での検証状況（手順詳細：[docs/kiosk_pentest_checklist.md](../docs/kiosk_pentest_checklist.md)）：

1. `【未検証】` ロックダウン済み GNOME Shell 50 セッション（`cleangate-kiosk`）上での Google Chrome（`--ozone-platform=wayland --gtk-version=3 --enable-wayland-ime` ＋ `[('ibus', 'mozc-jp'), ('xkb', 'jp')]` 2 件構成固定）自動起動・日本語入力・変換候補表示（評価機実機 A/B テストにて `s2` 単独 1 件=NG / `s3` 2 件構成＋`--kiosk`=自動起動・日本語入力ともに **`【確認済み】`**。堅牢 `cleangate-kiosk.json`＋`dconf` ロック維持本番版での最終確認待ち）。※`--password-store=basic` による Keyring ダイアログ抑止および起動時正鍵 USB 抜去保管ポップアップ動作は v1.29〜v1.30 実機で **`【確認済み】`**。
2. `【確認済み】` `cleangate-app.service` の `MemoryDenyWriteExecute=yes` および `SystemCallFilter=@system-service` 下での起動・疎通と `systemd-analyze security` スコア（実測 **`1.5 OK`**、目標 `4.0` 以下を達成）。
3. `【確認済み】` 正鍵 USB による無人起動〜自動ログイン、およびアプリ内「保守モードへ切替」（`enter_maintenance`）による GDM3 ログイン画面への確実な切替（`cg-admin` ログイン確認済み）。
4. `【確認済み】` 承認済みデータ交換 USB での匿名化・保存・画面上「USB を安全に取り外す」一連動作、および Chrome `NewTabPageLocation` による `Ctrl+T` 誤操作時の自動復帰（v1.29 実機確認済み）。
5. `【未検証】` `reload-touchpad.service` による 2 本指スクロール維持、フタ閉めサスペンド復帰＋アプリ無操作 3 分自動ロック、および 7 領域脱出テスト全 PASS。

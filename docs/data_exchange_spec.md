# Windows（業務用PC）⇔ Ubuntu（データ安全化PC）データ受け渡し・コード更新仕様

本ドキュメントは、AI CleanGate（ゾーン2：物理的エアギャップ環境）と業務用 PC（ゾーン1：Windows）の間で、USB メモリを介して安全にデータを搬入・搬出する手順、およびプログラム・設定ファイルをオフラインで更新反映する標準仕様を定める。

---

## 1. 媒体・フォーマット・文字コード規定

| 項目 | 規定値 | 理由・補足 |
| :--- | :--- | :--- |
| **受け渡し手段** | USB メモリ（物理搬送） | データ安全化 PC（Ubuntu）は有線／無線の通信経路を完全遮断しているため |
| **ファイルシステム** | **`exFAT`** | Windows / Ubuntu 双方で標準読み書き可能、4GB 超ファイル対応、NTFS の Read-Only 化トラブル回避 |
| **文字コード** | **`UTF-8`（BOM なし）** | Python / Linux ツールでのパースエラー（`\ufeff` 混入）防止 |
| **改行コード** | **`LF`（`\n`）** | シェルスクリプトおよび Python / Linux 環境での誤動作防止 |

> [!NOTE]
> `exFAT` 上では Linux の実行権限（`chmod +x`）は保持されないため、スクリプトやプログラムは USB 上から直接実行せず、必ず Ubuntu 側のローカルディレクトリへコピーしてから実行する。

---

## 2. フォルダ構成（USB 側と Ubuntu 側の分離）

### 2.1 USB メモリ側（物理受け渡し専用）

外部への未確認データ・中間データ流出を防ぐため、USB メモリ上には**搬入用・搬出用・エラー確認用の 3 フォルダ**を配置する（Windows 側の [init-usb-data.bat](../scripts/init-usb-data.bat) で自動作成可能。Ubuntu 側は `DATA/` フォルダが存在しない USB を対象外として扱う）。

```text
USB:/DATA/
├── 01_RawData/       # 【搬入】匿名化前の生データ（Windows ➔ USB ➔ Ubuntu）
├── 04_CleanData/     # 【搬出】再検査・目視確認 OK 済みの安全データ（Ubuntu ➔ USB ➔ Windows）
└── 05_Error_Files/   # 【隔離】読み取り失敗・非対応形式・再検査 NG の要確認ファイル
```

> [!TIP]
> 番号を `01_`・`04_`・`05_` としておくことで、Ubuntu 側の処理ステップと一目で対応付けられる。

### 2.2 Ubuntu 本体側（LUKS 暗号化ローカルディスク内）

Ubuntu 内の作業ディレクトリ（例：`~/ai-cleangate/DATA/`）には、処理ライフサイクル全体に対応する **5 つのフォルダ** を配置する。

```text
~/ai-cleangate/DATA/
├── 01_RawData/       # 【取込】USB から取り込んだ処理待ち生データ
├── 02_Processing/    # 【処理中】匿名化エンジン実行中の一時領域
├── 03_Anonymized/    # 【仮出力】自動匿名化済み・再検査／目視確認前
├── 04_CleanData/     # 【承認済】再検査・目視確認 OK（USB への書き出し元）
└── 05_Error_Files/   # 【隔離】読み取り失敗・非対応形式・再検査 NG の要確認ファイル
```

**データフロー**：`USB:01_RawData` ➔ `Ubuntu:01_RawData` ➔ `02_Processing` ➔ `03_Anonymized` ➔（目視確認 OK）➔ `04_CleanData` ➔ `USB:04_CleanData`

---

## 3. セキュリティ運用ルール（USB とローカル領域の分離）

仕様書（6.2 データの分離保管・暗号化とライフサイクル管理）に基づき、情報漏洩・持ち出し事故を防ぐため以下を徹底する。

1. **USB 媒体への残存禁止**：
   - Ubuntu 側へ `01_RawData` を取り込んだ後、USB メモリ上の `01_RawData` は速やかに削除（または移動）し、生データが入ったままの USB を放置しない。
2. **中間データの外部持ち出し禁止**：
   - `02_Processing` および `03_Anonymized` は、原則として **Ubuntu 本体（LUKS 暗号化ディスク内）のローカル作業領域** でのみ扱う。
   - 搬出用 USB には、再検査および人間による目視確認が完了した **`04_CleanData` のみ** を書き出す（エラー調査が必要な場合のみ `05_Error_Files` を参照）。
3. **処理済み元データの消去**：
   - 匿名化および `04_CleanData` の搬出完了後、Ubuntu 内の処理済み元データ・中間一時ファイル・`03_Anonymized` は運用規程に基づき速やかに消去する。
4. **専用 USB メモリの利用**：
   - 本番運用時は組織が管理・承認した暗号化機能付き専用 USB メモリのみを使用する。

---

## 4. コード・設定ファイルのオフライン更新反映手法

評価検証機・本番機（ゾーン2）に **SSH 鍵や GitHub アクセストークン（PAT）等の認証情報を残さず**、かつエアギャップ状態（`cleangate-airgap on`）を維持したままプログラムを更新するため、コード反映は以下のオフライン手法で行う。

> [!IMPORTANT]
> 業務データ受け渡し用の領域（`DATA/`）とプログラム更新用ファイルは混同しないよう、別 USB または USB 内の別フォルダ（例：`UPDATE/`）で管理する。

### 手法 A：`git bundle` による履歴付きオフライン同期（推奨）

Git の変更履歴・差分確認（`git diff` / `git log`）を保ったまま、1 ファイルで安全に同期する手法。

1. **Windows 側（開発機）でバンドル作成**：
   ```powershell
   # 変更をコミットした状態で実行（例：USB ドライブが E: の場合）
   git bundle create E:\UPDATE\ai-cleangate.bundle --all
   ```
   ※ 必要に応じて `Get-FileHash E:\UPDATE\ai-cleangate.bundle -Algorithm SHA256` でハッシュ値を確認する。

2. **Ubuntu 側（安全化 PC）での取り込み**：
   * **初回のみ（`clone`）**：
     ```bash
     # Ubuntu 26.04 実機では /run/media/$USER/ 配下にマウントされる（環境により /media/$USER/）
     git clone /run/media/$USER/<USB名>/UPDATE/ai-cleangate.bundle ~/ai-cleangate-repo
     ```
   * **2 回目以降の更新（`pull`）**：
     ```bash
     cd ~/ai-cleangate-repo
     git pull /run/media/$USER/<USB名>/UPDATE/ai-cleangate.bundle master
     ```

### 手法 B：コードフォルダの直接コピー（簡易方式）

* USB から Ubuntu 側の作業ディレクトリへ `src/` や `scripts/` などのソースコードのみをコピーする。
* **注意点**：
  * Ubuntu 側の仮想環境（`.venv/`）や処理データ（`DATA/`）を上書き・削除しないこと。
  * `exFAT` では実行権限が消えるため、シェルスクリプト等はコピー後に `chmod +x` を再付与する（改行コードが混在した場合は `dos2unix` を実行）。

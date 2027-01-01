# **Ubuntu・Streamlitキオスク端末構築のセキュリティ原則と実装・運用スキル化ガイド**

UbuntuとStreamlitを組み合わせて安全かつ高可用なキオスク端末を構築し、組織内で再現可能なエンジニアリングスキルとして標準化するためには、**「物理・ファームウェア」「イミュータブルOS・カーネル」「Waylandコンポジタ」「Chromiumマネージドポリシー」「Streamlitアプリおよびsystemdサンドボックス」の5層による多層防御（Defense in Depth）**を体系化する必要がある。ブラウザの\--kiosk起動フラグや単一のOS制限に依存した構成は、仮想端末切替（Ctrl+Alt+F1–F6）、ファイル選択ダイアログ、印刷ダイアログ、あるいはブートローダ改ざんといった既知のキオスク脱出（Breakout）手法に対して無防備になりやすい。  
本ガイドでは、公的基準（CIS Ubuntu Linux 24.04 LTS Benchmark、NIST SP 1800-35、Canonical公式セキュリティ設計）、学術研究（Chromiumのサンドボックス脅威モデルおよびLinux権限昇格・電子試験端末研究）、および実務家の堅牢化事例を横断的に整理し、Streamlit固有のリスク（エラー詳細による内部情報漏洩、st.file\_uploaderを介したOSファイルピッカー露出、長時間稼働時のメモリリークとセッション残留）を抑止する実装仕様と自動検証・スキル化ブループリントを提示する。  
技術情報の根拠と適用範囲を正確に保つため、前提となる3つの制約を冒頭に明記する。  
**第一に、**Ubuntu上でのStreamlitキオスク構成に特化した査読済みの独立セキュリティ評価論文は確認されておらず、本稿のStreamlit対策は公開設定仕様、実務技術記事、および汎用Web・Linux堅牢化基準を統合した設計指針である。  
**第二に、**Snapの厳格隔離（Strict Confinement）は有力な防御層である一方、2026年7月に公開されたsnap-confineのローカル権限昇格脆弱性（CVE-2026-8933、CVSS 7.8）が示す通り、単一の隔離機構を絶対視せず継続的パッチ適用と最小権限分離を前提としなければならない。  
**第三に、**LUKS2とTPM 2.0による自動復号は無人再起動と保存データ暗号化を両立させる反面、PCR選択やディスクリートTPMバスの盗聴リスクに伴う運用・セキュリティ上のトレードオフを伴う。  
---

## **1\. キオスク端末構築の理論的原則とセキュリティ基準**

キオスク端末の構築ノウハウを属人的な手順書から汎用スキルへ昇華させる第一歩は、脅威モデルと業界標準のセキュリティ基準に各設定項目の根拠を紐づけることである。キオスク端末は「不特定多数の利用者による物理的接触」と「単一アプリケーションへの無人自動ログイン」という相反する要件を同時に満たす必要があり、通常のデスクトップPCやデータセンター内サーバーとは異なる攻撃対象領域（Attack Surface）を持つ。

### **脅威モデリングと学術的基盤**

設計段階におけるリスク抽出では、CIA三要素（機密性・完全性・可用性）およびSTRIDE脅威分類を基礎とし、OWASP Threat Dragonなどのツールを用いてアクター、プロセス、データフロー、信頼境界（Trust Boundary）を可視化することが標準的アプローチとされている。Ross Andersonの『Security Engineering』をはじめとするセキュリティ工学の古典的文献や、情報流モデルを用いて脅威を分析する電子試験（e-exam）端末の学術研究が示す通り、キオスク端末では利用者が端末の物理インターフェースを直接操作できる前提で境界越えの経路を網羅的に洗い出す必要がある。  
Webブラウザをフロントエンドとするキオスクの理論的基盤は、Stanford SecLabによるChromiumセキュリティアーキテクチャ論文に集約されている。同論文は、攻撃者が未知のレンダリングエンジン脆弱性を悪用しても永続的マルウェアの設置やローカルファイルの機密情報読み取りを達成できないよう、レンダリングプロセスをシステムコール制限付きのサンドボックス内に隔離する設計を定義した。  
しかし同研究が明示している通り、**Chromiumのアーキテクチャ自体はWebサイト側のXSS、CSRF、ヘッダインジェクション等の脆弱性からアプリケーションを保護しない**。キオスク端末内でStreamlitサーバーをローカル実行する場合、Webアプリ側の欠陥はOSローカルプロセスへの侵入起点となり得るため、ブラウザ層とアプリ実行層で互いに独立した隔離境界を設けなければならない。  
また、Linux環境における特権昇格対策（ユーザープロセスによる直接メモリ上書きの緩和など）や公開キオスク端末の完全性確保をテーマとした学術研究も継続して発表されているが、Streamlitランタイム特有の挙動を直接対象とした査読研究は存在しないため、アプリ層は汎用Linuxプロセス隔離の原則を厳格に当てはめる設計が求められる。

### **公式ガイドラインとコンプライアンス基準**

Ubuntuキオスクの設計および監査ベースラインとして参照すべき主要な公式標準と業界フレームワークは、以下の4系統に整理できる。

| 基準・フレームワーク | 発行元・位置づけ | キオスク構築における主な適用領域と要件 | 根拠・特徴 |
| :---- | :---- | :---- | :---- |
| **Ubuntu Security Architecture** | Canonical公式技術文書 | 外部信頼境界からハードウェアまでの4層ビューで未信頼入力の仲介点を定義。デフォルト有効・オプトイン・プラットフォーム依存の保護機能を峻別し、EUサイバーレジリエンス法（CRA）等の技術文書作成を支援 | OSベンダー公式基準 |
| **CIS Ubuntu Linux 24.04 LTS Benchmark** | Center for Internet Security (CIS) | CISGuardの集計（v1.0.0）によれば全7セクション・計311項目（Level 1: 243項目、Level 2: 68項目、最大セクションはログ・監査の71項目・23%）で構成。AppArmorのブートローダ有効化とプロファイル適用（enforce/complain）、usb-storage無効化、UFW、PAM/SSH強化を規定。NIST SP 800-53（CM-7、IA-3等）およびSTIG（V-230498等）に対応 | 国際的ベンチマーク標準（v1.0.0 / v2.0.0） |
| **NIST SP 1800-35 (Zero Trust Hardening)** | NIST (NCCoE) | 不要なOS・ネットワークサービスの停止、RBACによる最小権限、保存データ暗号化（Encryption at Rest）、NTP時刻同期、集中ログ監視、パッチ適用、警告バナー設定を規定 | 政府機関・ゼロトラスト指針 |
| **Mir / Ubuntu Frame Threat Model** | Canonical公式文書 | Snap境界内にMirシェル・VNCサーバー・OSK（オンスクリーンキーボード）を閉じ込め、Display・User・App・Snapdとの外部相互作用を定義。OWASP形式のセキュリティイベントログ（sys\_startup、sys\_shutdown、sys\_crash）を標準エラー出力へ記録 | キオスク専用コンポジタ公式設計 |

キオスク端末をスキル化する際は、これらの基準を無批判に全項目適用するのではなく、「自動ログインの必要性」や「ローカルタッチ操作の許可」といった業務要件と衝突する統制項目を明示的に抽出し、代替の補償コントロール（物理施錠や読み取り専用ルート化など）とセットで例外定義を文書化することが実務上の要点となる。  
---

## **2\. アーキテクチャ選定：Wayland対X11およびOS構成のトレードオフ**

UbuntuでWebキオスクを構築する際の基本アーキテクチャは、「ディスプレイサーバープロトコル（Wayland対X11）」と「OS基盤およびルートファイルシステム保護方式（Ubuntu Core対Ubuntu 24.04 LTS \+ OverlayFS）」の2軸で選定する。この多層構成における信頼境界と遮断対象の全体像を以下に示す。

### **Waylandコンポジタ対レガシーX11のアーキテクチャ比較**

新規のUbuntuキオスク構築においては、**Waylandベースのコンポジタを標準採用し、X11はWayland非対応の旧式ハードウェア、ドライバ、または専用周辺機器が存在する場合の例外措置に限定する**のが現代的な実務標準である。  
その最大の根拠はディスプレイサーバーの分離モデルの違いにある。1984年に設計されたX11はセキュリティを主眼としたプロトコルではなく、クライアント間の厳格な隔離が存在しないため、任意のX11アプリケーションがシステム全体のキー入力を盗聴（キーロギング）し、他ウィンドウのスクリーンショットを無許可で撮影し、偽装入力イベントを注入できる構造的欠陥を抱えている。これに対しWaylandはサーフェス単位で入力と描画バッファを独立管理するため、他アプリケーションの入力傍受、偽装イベント生成、明示的許可（xdg-desktop-portalおよびPipeWire等）を伴わない画面キャプチャをアーキテクチャレベルで防ぐ。さらに、タッチスクリーン操作、高DPIディスプレイでの端数スケーリング（125%・150%等）、ネイティブVSyncによるティアリング防止といったキオスク表示品質の面でもWaylandが優位に立つ。  
ただし、実務上のトレードオフも無視できない。ある技術ブログの2026年比較記事では、コンポジティングを無効化した素のX11はCPU使用率3.72%と極めて軽量である一方、現代的なデスクトップでコンポジティングを有効化すると9.8%へ上昇するベンチマーク値が紹介されている。また、Phoronixが報じたPorteuX環境での電力効率測定でも、X11上のLXDE/OpenboxがWayland環境よりわずかに省電力であったとされる。さらに、xdotoolのようなX11前提の操作自動化ツールや一部レガシーGUI資産はWaylandで直接動作しない。こうした制約を踏まえ、省電力性や旧式ドライバ互換性が最優先となる特殊案件を除き、攻撃対象領域が小さいWaylandコンポジタ群から要件に適合する製品を選定するのが合理的である。

| キオスク構成スタック | ディスプレイ基盤 | 構造的特徴と適したユースケース | セキュリティ特性と実務上の注意点 |
| :---- | :---- | :---- | :---- |
| **Ubuntu Frame** (Canonical Snap) | Wayland (Mirベース) | 単一フルスクリーンシェルをSnapとして提供。Ubuntu CoreおよびUbuntu Classicの双方で動作し、タッチ入力・OSK・リモート保守用VNCを統合 | Strict Confinement（AppArmor・eBPF Seccomp・cgroup/udev）により強固な隔離を実現。ただしsnapd自体の脆弱性（CVE-2026-8933等）への迅速な更新が必須 |
| **GNOME Kiosk** (gnome-kiosk-script-wayland) | Wayland (Mutterベース) | Ubuntu 24.04 LTS標準リポジトリから導入可能。AccountsService経由で専用キオスクセッションを起動し、マルチアプリやタッチ操作にも対応 | Ubuntu 24.04およびOverlayFSとの親和性が高い。dconfによるVT切替ショートカット無効化などの設定管理が容易 |
| **Cage** | Wayland (wlrootsベース) | 単一アプリ最大化に特化した超軽量コンポジタ。ウィンドウ装飾やアプリ切替機構自体を持たない | 稼働部品が最小で攻撃対象領域が最も小さい。ただしChromium内のCtrl+T/Ctrl+W等は防げないためブラウザポリシー併用が必須 |
| **LightDM \+ Openbox** | レガシーX11 | 古くから実績のある軽量X11キオスク構成 | X11固有のクライアント非分離リスクを抱える。xorg.confのDontVTSwitch設定やキーバインド除去が必要であり、新規構築では非推奨 |

### **Snap隔離の現実とCVE-2026-8933からの教訓**

Ubuntu CoreとUbuntu Frameの組み合わせは、コアファイルシステムおよび各Snapパッケージが読み取り専用で提供され、Snapdが管理するインターフェース（Waylandソケット共有など）経由でのみ明示的に許可されたリソースへアクセスできるため、大規模IoT・サイネージ展開において高い隔離性を持つ。なお、開発用のdevmodeや制限のないclassic隔離はサンドボックス保護を事実上解除するため、本番キオスクでは必ずstrict隔離であることをsnap info \| grep confinementで確認する必要がある。  
しかし、Snap隔離を単体で完全な防壁とみなしてはならない。Qualys Threat Research Unit（TRU）のアドバイザリに基づく2026年7月のセキュリティ報道によれば、Ubuntu Desktop 24.04 / 25.10 / 26.04のデフォルト構成に影響するsnap-confineのローカル権限昇格脆弱性**CVE-2026-8933**（CVSS 7.8 High）が公開された。  
同報道によれば、この脆弱性は過去の競合状態脆弱性（CVE-2021-44731）を受けてCanonicalがset-uid-rootから最小権限のset-capabilitiesモデルへ移行した堅牢化改修の副作用として生じたものである。呼び出し元ユーザーの実効UIDで動作しつつroot相当のcapabilityを保持した状態で/tmp下に一時ディレクトリを作成する処理に2段階の競合状態が発生し、FUSEマウント、シンボリックリンクによる0666権限拡張とfchown()、さらに/run/udev/rules.d/への悪意あるルール設置を組み合わせることでAppArmorを回避してroot権限を奪取し得ることが示された。  
Canonicalはすでに修正パッチを公開しているが、この事例はサンドボックス基盤自体にも脆弱性が生じ得るという現実を示しており、キオスク端末においてはローカルコード実行の足がかりを与えないブラウザ・アプリ制御と、snapdを含む継続的パッチ適用の両立が不可欠である。

### **Ubuntu 24.04 LTS \+ OverlayFSによるイミュータブル運用設計**

フルSnap環境のUbuntu Coreは堅牢である一方、Python/Streamlitアプリケーションやカスタム周辺機器ドライバを独自Snap化する保守負荷が高い。標準的なUbuntu 24.04 LTSを採用しつつイミュータビリティと突然の電源断への耐性を確保する実務的アプローチが、**overlayrootパッケージを用いたOverlayFSによるルートファイルシステムの読み取り専用（RO）化**である。  
Ubuntu 24.04 LTSと120 GB産業用SSDを用いた実務構築事例では、以下のパーティション分離設計とoverlayroot設定が採用されている。

| マウントポイント | 実務事例の容量・形式（120 GB SSD） | マウント属性 | 設計上の役割とセキュリティ効果 |
| :---- | :---- | :---- | :---- |
| /boot/efi | 約1.5 GB (VFAT/FAT32) | 起動領域 | UEFIブートローダ格納領域 |
| / (ルート) | 約95 GB (ext4) | **読み取り専用 (RO)** (overlayroot) | すべての書き込みをRAM（tmpfs）へリダイレクト。強制電源断によるFS破損を防ぎ、改ざんが生じても再起動で初期状態へ自動復元される |
| swap | 約2 GB | スワップ | overlayrootのswap=1指定時、RAM上の一時書き込み領域の退避先として機能 |
| /opt | 約20 GB (ext4) | **読み書き可能 (RW)** | Streamlitアプリ配置先や永続ログ・キャッシュ保存用。recurse=0によりOverlayFSの再帰適用対象から除外し、永続領域を局所化 |

overlayrootの導入は、sudo apt update && sudo apt install overlayrootを実行後、/etc/overlayroot.confに以下を記述して再起動する（有効化後はdf \-hで/がoverlayrootとなり、/media/root-roおよび/media/root-rwが出現する）。

```
# /etc/overlayroot.conf
overlayroot_cfgdisk="disabled"
overlayroot="tmpfs:swap=1,recurse=0"
```

運用上の重要な注意点として、overlayroot有効時はルート領域へのパッケージ更新が再起動で揮発するため、自動アップデートはそのままでは永続化されない。したがって、計画メンテナンス時には以下の4段階ワークフローを標準手順として組み込む必要がある。

1. SSHで端末へ接続し、sudo overlayroot-chrootを実行して下層の書き込み可能ルート環境へ入る。  
2. /etc/overlayroot.conf内のoverlayroot=行をコメントアウトし、exit後にsudo rebootで再起動する。  
3. 書き込み可能状態でOSセキュリティパッチ、ブラウザ更新、Streamlitパッケージ更新、および動作確認を実施する。  
4. /etc/overlayroot.confのコメントアウトを解除して再度sudo rebootし、読み取り専用保護へ復帰させる。

---

## **3\. 物理・ファームウェア・OS基盤の多層防御実装**

キオスク端末は不特定多数が筐体やケーブルに直接触れられる環境へ設置されることが多いため、上位のブラウザやアプリを堅牢化しても、起動時のブート介入やUSBポートからの悪意あるデバイス挿入を許せば即座にOS権限を奪取される。ここではハードウェアに近い層から順に必須の防御実装を定義する。

### **UEFI/BIOSおよびGRUB2ブートローダの保護**

ファームウェア層では、UEFI/BIOS管理者パスワードを設定して外部USBメディア等からの起動を禁止し、Secure Bootを有効化する。あわせて停電復旧後の無人起動を保証するため、電源管理設定の「Restore AC Power Loss」を「Always On」（またはWake-on-LAN併用）に設定しておく。  
OS起動直前のGRUB2メニューが無防備な場合、攻撃者はeキーでカーネルパラメータにinit=/bin/shを追記するか、cキーでGRUBコンソールを起動することで認証なしにrootシェルを獲得できる。Ubuntuにおける適切なGRUB2保護手順は次の通りである。

1. grub-mkpasswd-pbkdf2コマンドでPBKDF2-SHA512ハッシュを生成する（平文のpasswordディレクティブは使用しない）。  
2. /etc/grub.d/40\_customにset superusers="kioskadmin"およびpassword\_pbkdf2 kioskadmin grub.pbkdf2.sha512.10000.\<ハッシュ値\>を追記する。  
3. 無人再起動を維持するため、/etc/grub.d/10\_linux内で**通常のUbuntu起動エントリー（**$os`を出力する側の`menuentry`行）のみ**に`--unrestricted`オプションを付与する。4.`sudoupdate-grub`を実行して`/boot/grub/grub.cfg`を再生成し、再起動後に通常起動が無認証で通過する一方、`e`・`c`・リカバリーモード選択で認証が求められることを検証する。ここで厳守すべき実務原則が2点ある。第一に、`/boot/grub/grub.cfg`を直接編集してはならない（カーネル更新時の`update-grub`で上書き消去されるため）。第二に、`--unrestricted`を「Advancedoptions（リカバリーモードを含む）」側へ付与してしまうとリカバリーモードが無認証で起動可能になるため、通常起動エントリーのみに限定することである。###ディスク暗号化（LUKS2+TPM2.0自動復号）のトレードオフ端末盗難やSSD抜き取りによるデータ解析を防ぐにはLUKS2フルディスク暗号化が有効であり、無人再起動との両立手段として`systemd-cryptenroll`（Ubuntu24.04では`dracut`との併用）または`clevis`を用いたTPM2.0自動アンロック構成が存在する。しかし、セキュリティ研究者や実務家の検証報告が示す通り、TPM2.0自動復号は万能ではなく、以下の深刻なトレードオフを理解した上で採否と設計を決定しなければならない。|リスク・設計論点|技術的メカニズムと報告されている攻撃事例|推奨される対策と設計方針||:---|:---|:---||**ディスクリートTPMバスの盗聴**|マザーボード上の独立TPMチップでは復号鍵がCPUへ未暗号化のLPC/SPIバス経由で流れる。技術ブログで引用された検証によれば、2019年にPulseSecurityが実証し、2024年にはThomasRoth氏が安価なRaspberryPiPicoを用いて43秒で鍵を窃取するデモを成功させた|CPU内蔵型のファームウェアTPM（fTPM）を搭載したハードウェアを選定し、物理的な施錠筐体を併用する||**PCR7単独バインドのバイパス**|SecureBoot状態（PCR7）のみへバインドするとOS更新時の起動失敗は減るが、initramfsやカーネルコマンドラインが保護されない。2025年の技術ブログでは偽LUKSパーティションへの差し替えでinitramfsシェルを出し約10分で正規鍵を抽出する手法が報告され、PulseSecurityもClevisでEnter連打により緊急シェルへ落とすバイパスを報告している|緊急シェルへのフォールバックを封鎖する。より厳格なブートチェーン保護としてPCR4+7等の拡張バインドや、次世代構成（Ubuntu26.04+向け等で議論される`shim->systemd-boot->UKI`の署名付き統合イメージ）を要件に応じて評価する||**厳格なPCRバインドに伴う更新時の起動不能**|カーネルやinitramfs計測値まで広くバインドするとEvilMaid攻撃耐性は高まる一方、カーネル更新のたびに計測値が変化し自動復号が失敗して現地でのリカバリーキー入力と再登録が必要になる|LUKSリカバリーキーを管理台帳へ厳重保管し、メンテナンス手順にTPMスロット再登録（`systemd-cryptenroll--wipe-slottpm2...`）を組み込む|以上の限界を踏まえると、キオスク端末では**ローカルディスクに長期的な個人情報や機密シークレットを極力保存しない（ステートレス化）**設計を最優先とし、LUKS2+TPM2.0は「ストレージ単体盗難時のオフライン解析防御」として位置づけるのが現実的である。###USBGuardと`usb-storage`無効化による物理インターフェース防御物理USBポートへの不正ストレージやBadUSB（キーボードに偽装して自動コマンド入力を行うHID攻撃デバイス）の接続は、キオスク脱出の最も直接的な脅威である。CISUbuntu24.04Benchmarkではカーネルモジュール`usb-storage`の無効化が求められるが、HID偽装型のBadUSBには対応できないため、カーネルレベルでUSBデバイス認可を制御する**USBGuard**の併用が不可欠となる。USBGuard導入における最大の失敗パターンは、初期ポリシー未生成のままサービスを起動し、タッチパネルや内部USBコントローラまで一括遮断して操作不能に陥ることである。安全な導入は次の順序を厳守する。1.パッケージをインストールする（`sudoaptupdate&&sudoaptinstallusbguard`）。2.必要最小限の正規機器（タッチパネル、内蔵ハブ等）のみを接続した状態で初期ポリシーを生成する（`sudousbguardgenerate-policy|sudotee/etc/usbguard/rules.conf`）。3.`/etc/usbguard/rules.conf`を編集し、正規デバイスをVendor/ProductID・ファームウェアハッシュ（`hash`）・インターフェースクラスでホワイトリスト化し、マスストレージの即時拒否とデフォルト拒否を末尾へ記述する。4.非特権ユーザーによるルール改ざんを防ぐため、所有者と権限を厳格化する（`sudochownroot:root/etc/usbguard/rules.conf&&sudochmod0600/etc/usbguard/rules.conf`）。5.サービスを有効化し（`sudosystemctlenableusbguard&&sudosystemctlstartusbguard`）、`sudousbguardlist-devices`で認可状態を確認する。`/etc/usbguard/rules.conf`では、USBハブ（`09:00:00`）と正規HID機器（キーボード`03:01:01`、マウス/タッチ`03:01:02`）をハッシュ付きで許可し、マスストレージ（`08:06:50`）には`block`より強力なカーネルレベル即時切断を行う`reject`を適用する。#/etc/usbguard/rules.conf（構成例）allowid1d6b:0002name"LinuxFoundation2.0roothub"with-interface09:00:00allowid046d:c52bhash""name"AuthorizedInputDevice"with-interface03:01:0103:01:02rejectwith-interface08:06:50block重要な限界として、**USBGuardは高度なBadUSBを100%防ぐものではない**。認可済みデバイスのVendor/ProductIDや記述子を精巧に偽装する攻撃に対してはソフトウェア制御のみでは突破され得るため、未使用USBポートの物理的封鎖およびUSBGuardイベントログの`rsyslog`連携・アラート監視を必ず組み合わせる。###カーネル・仮想端末・権限・ネットワークおよびエアギャップ対策OS層で脱出経路を閉じるための残りの必須制御は4点に集約される。第一に、**MagicSysRqキーと仮想端末（VT）切替の多層無効化**である。LinuxカーネルのMagicSysRq機能（`Alt+PrtSc+R/E/I/S/U/B`）は強制再起動やプロセス終了を引き起こせるため、`/etc/sysctl.d/99-disable-sysrq.conf`に`kernel.sysrq=0`を記述し`sudosysctl-p/etc/sysctl.d/99-disable-sysrq.conf`で永続的に無効化する。また、`Ctrl+Alt+F1–F6`による仮想コンソール（TTY）切替はキオスク脱出の定番経路である。`/etc/systemd/logind.conf`で`NAutoVTs=0`を設定して`systemd-logind`を再読み込みするだけでは環境によって暗転画面へ遷移する場合があるため、コンポジタ側のキーバインド無効化を重ねる。GNOMEWaylandでは`dconfwrite/org/gnome/mutter/wayland/keybindings/switch-to-session-N"['']"`（`N`は1〜12）で切替バインドを空にし、コンソールキーマップ層（`/etc/console-setup/remap.inc`編集後に`sudodpkg-reconfigureconsole-setup-phigh`を実行）でも切替キーを無効化する。あわせて、スクリーンリーダーやスティッキーキー等のアクセシビリティ（a11y）ショートカットはキオスク入力フィルタの背後で動作しやすく見落とされがちな脱出経路であるため、業務上不要なa11yショートカットも確実に停止する。第二に、**最小権限ユーザー分離とAppArmor強制適用**である。キオスク表示用の専用ユーザー（例：`kiosk`）は`sudo`権限を持たない一般ユーザーとして作成し、不要なシステムグループから除外する（シリアル機器連携など必須のハードウェアグループのみ個別付与）。さらにCISBenchmarkに従い、`/etc/default/grub`で`apparmor=1`を有効化し、AppArmorプロファイルが機能している状態を維持する。第三に、**ネットワークおよび保守用SSHの厳格化**である。UFWまたはnftablesによりインバウンド通信を原則遮断し、保守用SSHは管理セグメントからのみ許可した上で、`PermitRootLoginno`、`MaxAuthTries3`、`LoginGraceTime30`、公開鍵認証（可能であればTOTPによる多要素認証を併用）を設定する。画面とキーボードをロックしたキオスク端末ではSSHが主要な安全復旧経路となるため、キオスクモード有効化前に必ず接続と復元手順を検証しておく。第四に、**オフライン・エアギャップ運用の設計**である。外部通信不要のスタンドアロン端末では、BIOSおよび`rfkill`・ドライバブラックリストによりWi-Fi/Bluetooth等の無線インターフェースを確実に遮断する。オフライン端末へのパッチ適用については、対象端末で署名ファイルを生成しオンライン端末でパッケージを取得・持ち込む`apt-offline`（`apt-offlinesetupdate.sig--update`->`apt-offlineget`->`apt-offlineinstall`）の3段階手順、または大規模運用であればUbuntuProのエアギャップ契約サーバーおよびローカルミラー構築を採用することで、ネットワーク隔離と脆弱性対応を両立できる。---##4.キオスク脱出（Breakout）脅威とChromiumマネージドポリシー制御簡易なキオスク構築手順の多くは`chromium--kiosk`の起動と自動ログイン設定のみで完結している。しかしペネトレーションテストの実務知見が示す通り、`--kiosk`フラグはアドレスバーやタブを隠すに過ぎず、ブラウザ内部機能やOS連携ダイアログを介した脱出経路を封鎖しない。Linux・ブラウザ・Streamlitキオスクにおける7大脱出経路と、それらを多層で封殺する技術コントロールの対応を以下に示す。###Chromium/ChromeEnterpriseマネージドポリシーの厳格設定Linux上のGoogleChromeおよびChromiumは、200以上の設定項目をOS管理者側で強制制御できるマネージドポリシー機構を備えている。必ず利用者が上書き可能な`recommended`ディレクトリではなく、管理者以外の書き込みを禁止した**`managed`ディレクトリ**へ配置する。配置先はGoogleChromeでは`/etc/opt/chrome/policies/managed/[cite:7,71,73]、Chromiumでは`/etc/chromium/policies/managed/`（パッケージ形態によっては`/etc/chromium-browser/policies/managed/`）となる[cite:74,75]。複数のJSONファイルに同一ポリシーキーが重複した場合の適用挙動は未定義となるため、キオスク端末では単一のJSONファイル（例：`kios{k}_{p}olicy.json`）で一元管理する。ローカル実行するStreamlitアプリケーションのみを許可する場合のマネージドポリシー構成例を以下に示す（URLリストは最大1,000件まで登録可能）。```json"DeveloperToolsAvailability":2,"DownloadRestrictions":3,"PrintingEnabled":false,"AllowFileSelectionDialogs":false,"EditBookmarksEnabled":false,"FullscreenAllowed":true,"URLBlocklist":["*","chrome://*","file://*","view-source:*","javascript:*"],"URLAllowlist":["http://127.0.0.1:8501","http://localhost:8501"]```このポリシー設計には、実務で極めて頻繁に見落とされる**3つの技術的盲点**への対策が組み込まれている。第一に、**`DownloadRestrictions`だけではファイル保存やOSダイアログ起動を防げない**点である。Google公式ヘルプが明記する通り、`DownloadRestrictions`（設定値`0`〜`4`で段階制御。導入時は`chrome://policy`および公式定義で「すべてのダウンロードをブロック」に対応する値を確認する）はダウンロードリンクや「名前を付けてリンク先を保存」のみを対象とし、「ページを別名で保存」や「印刷->PDF形式で保存」には適用されない。したがって、必ず**`PrintingEnabled:false`**を併用して印刷ダイアログ経由のファイルシステム露出を封鎖する必要がある。第二に、**`AllowFileSelectionDialogs:false`**の決定的役割である。Webページ上の``要素がクリックされるとOS標準のファイル選択ダイアログが開き、キオスクユーザーが読み取り可能なローカルファイルシステムを探索する足がかりとなる。本ポリシーを`false`に固定することで、ファイル選択ダイアログは一切表示されず無条件にキャンセル操作として処理される。第三に、**デバイス連携WebAPIとブラウザ状態の衛生管理**である。WebUSB、Bluetooth、MediaDevices（カメラ・マイク）等のWebAPIは業務上不要であればポリシーで制限し、必要な場合のみ`AudioCaptureAllowedUrls`や`VideoCaptureAllowedUrls`のようにオリジン単位で許可を絞る。適用確認はステージング環境で`chrome://policy`を開き、各ポリシーのステータスが`OK`かつレベルが`mandatory`であることを検証する（本番では`chrome://*`をブロックする）。さらに、強制電源断後の再起動時に「ページが正しく終了しませんでした」という復元バブルが表示されるのを防ぐため、起動前スクリプトでChromiumの`Preferences`ファイル内の`"exite{d}_{c}leanly"`を`true`へ書き換えるクリーンアップ処理を組み込み、パスワード保存・自動入力（Autofill）・閲覧履歴の保存も無効化して共有端末における他者情報の残留を排除する。---##5.StreamlitWebアプリケーション固有のセキュリティ設計とプロセス隔離OSとブラウザを厳格にロックダウンしても、その上で動作するStreamlitアプリケーションとPython実行環境が無防備であれば、UI操作や入力値を通じてサーバー側プロセスを侵害される危険が残る。Streamlitは迅速なデータアプリ開発を主眼としたフレームワークであるため、デフォルト設定のままキオスク本番端末へ投入すると、内部情報漏洩、脱出ダイアログ誘発、長時間稼働時のメモリ枯渇といった固有のリスクが顕在化する。###本番用`.streamlit/config.toml`の堅牢化Streamlitはグローバル設定（`~/.streamlit/config.toml`）とプロジェクトディレクトリ設定（`$CWD/.streamlit/config.toml）を結合して読み込み、後者を優先適用する。本番運用では開発用設定から分離した本番設定ファイル（config.prod.toml等）を用意し、非rootユーザー実行かつアプリ側から書き換え不能な権限で配置するのが基本原則である。なお、StreamlitのネットワークバインドやCORS・XSRF保護を含む全設定オプションの最新公式リファレンス全体は参照情報に含まれていないため、以下では仕様が確認されている主要ディレクティブを中心に整理し、ネットワークバインド（ループバック限定）およびCORS/XSRF保護に関するキー名は導入するStreamlitバージョンの公式config.toml定義と照合して明示的に設定する前提とする。

```
# /opt/kiosk-app/.streamlit/config.toml（確認済み主要セキュリティ設定の例）
[server]
runOnSave = false
maxUploadSize = 1
disconnectedSessionTTL = 30
# 利用バージョンの公式仕様に従いループバック限定バインド・ヘッドレス・XSRF保護を明示設定
[client]
showErrorDetails = "none"
toolbarMode = "minimal"
[browser]
gatherUsageStats = false
```

各設定項目のセキュリティ上の役割と実務上の注意点は次の表の通りである。

| 設定キー | デフォルト値 | 推奨設定 | セキュリティ上の根拠と運用上の注意点 |
| :---- | :---- | :---- | :---- |
| client.showErrorDetails | "full" | "none" | デフォルトでは例外発生時にPythonの完全なスタックトレースや内部パスが画面露出する。"none"により偵察情報の漏洩を遮断 |
| client.toolbarMode | "auto" | "minimal" | 右上の開発者メニューや設定ダイアログ表示を抑制。バージョンや設定読み込み順により意図通り効かない事例も報告されているため実機での目視検証が必須 |
| client.disableDataExport | 環境依存 | 無効化検討 | テーブル等のデータ書き出しが不要な業務アプリではエクスポート機能を制限 |
| server.disconnectedSessionTTL | 120 (秒) | 30 (秒程度) | WebSocket切断後にセッション状態を保持する秒数を短縮し、再接続・切替時のメモリ解放と前利用者の状態破棄を促進 |
| server.maxUploadSize | 200 (MB) | 1 (MB等極小値) | 大容量アップロードによるメモリ・ディスク枯渇（DoS）リスクを抑制 |
| server.runOnSave | false | false | ファイル変更検知による意図しない自動再実行を防止 |
| browser.gatherUsageStats | true | false | 利用統計の外部送信を停止し、プライバシー保護とエアギャップ環境での不要な外部通信エラーを回避 |

また、ローカルキオスク構成ではStreamlitサーバーをループバックインターフェースのみに限定してバインドし、LAN上の他端末から直接アクセスできないようファイアウォール（UFW/nftables）と二重で保護する。逆に外部サーバー上のStreamlitへキオスクから接続する構成をとる場合は、TLS終端（ピア検証を含む暗号化通信）とネットワーク分離を必須要件とする。

### **Streamlitコンポーネント固有の危険：st.file\_uploaderと長時間稼働時の状態・メモリ衛生**

Streamlitアプリをキオスク向けに設計・改修する際には、フレームワーク特有の2つのリスクに対するルールを標準化する必要がある。  
第一は、**st.file\_uploaderの原則禁止**である。同ウィジェットはブラウザ経由でOSのファイル選択ダイアログを起動するトリガーとなり、キオスク脱出の直接的な原因になり得る。加えて、Streamlit公式APIドキュメント自体が、st.file\_uploaderのtype引数による拡張子指定は「ベストエフォートの確認に過ぎず、他形式や偽装拡張子のファイルアップロードに対するセキュリティ保証を提供しない」と明言している。st.file\_uploaderが返すUploadedFileはPython標準のio.BytesIOを継承したインメモリデータであり、専用スキャナ連携などで外部データ取り込みが不可避な場合であっても、ブラウザのファイルダイアログを介さずバックエンド側の隔離ディレクトリ監視とファイル内容（マジックバイト等）の厳格検証へ設計を置き換えるべきである。  
第二は、**共有端末におけるセッション衛生管理と24時間稼働時のメモリリーク対策**である。Streamlitはユーザーごとに独立したセッションでst.session\_stateを管理する。一般の業務Webアプリ解説では「無操作タイムアウト（一部マネージド環境で15分など）やページ再読込による状態消失を防ぐため、JSONファイルやDBへ状態を保存・復元する」手法が推奨されるが、**不特定多数が交代で利用するキオスク端末では設計思想を逆転させなければならない**。前利用者が入力途中で離席した際に個人情報が画面へ残留するリスクを防ぐため、操作完了時または一定時間の無操作検知時にst.session\_stateを完全消去して初期画面へ戻すアイドルリセット機構を組み込む必要がある。  
さらに、Streamlitはタブの開閉や長時間稼働を繰り返す環境において、セッション状態が適切に解放されずメモリ使用量が増加し続ける現象がGitHub Issueや公式コミュニティで繰り返し報告されている。これに対処するため、アプリケーション側では@st.cache\_resource(ttl=360)のように必ずキャッシュのTTL（有効期限）を設定するとともに、次項のsystemd cgroupリソース上限および定期再起動・ウォッチドッグ復旧を併用して長期安定稼働を担保する。

### **systemdサンドボックスによるStreamlitプロセスの隔離（Ubuntu 24.04 / cgroup v2）**

多層防御を完結させる要が、**「Chromiumを実行するユーザー（kiosk）」と「Streamlitを実行するサービスユーザー（streamlit-svc）」の権限分離**、および**systemdサンドボックス機能によるStreamlitプロセスの隔離**である。Ubuntu 22.04および24.04 LTSはcgroup v2をデフォルト採用しており、サンドボックス制限とリソース上限（MemoryMax、CPUQuota）を統合適用できる。さらにUbuntu 24.04のsystemd v252以降では、MemoryDenyWriteExecute=yesやRestrictRealtime=yesも従来のcgroup v1環境で見られたJIT互換性問題を解消し安定稼働するようになったと報告されている。  
ローカルStreamlitサーバー向けの堅牢化systemdユニットファイル構成例を以下に示す。

```
# /etc/systemd/system/streamlit-kiosk.service
[Unit]
Description=Hardened Streamlit Kiosk Application
After=network.target
[Service]
Type=simple
User=streamlit-svc
Group=streamlit-svc
WorkingDirectory=/opt/kiosk-app
ExecStart=/opt/kiosk-app/.venv/bin/streamlit run /opt/kiosk-app/app.py
Restart=always
RestartSec=3
# ファイルシステム隔離
ProtectSystem=strict
ReadWritePaths=/opt/kiosk-app/runtime_data
ProtectHome=yes
PrivateTmp=yes
# 権限・カーネル保護
NoNewPrivileges=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
RestrictRealtime=yes
# システムコールおよびメモリ保護（Python拡張との互換性をステージングで要検証）
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM
MemoryDenyWriteExecute=yes
# cgroup v2 リソース上限（メモリリーク・Fork爆弾対策）
MemoryMax=1G
CPUQuota=80%
TasksMax=128
[Install]
WantedBy=multi-user.target
```

適用時の実務ノウハウとして、SystemCallFilter=@system-serviceには必ず**SystemCallErrorNumber=EPERM**を併記し、禁止システムコール呼び出し時にSIGSYSで即座にプロセスが墜落するのではなくエラーを返す挙動へ制御する。  
また、本番ユニットを直接書き換えるのではなくsudo systemctl edit streamlit-kiosk.serviceによるオーバーライド形式（/etc/systemd/system/streamlit-kiosk.service.d/override.conf）で段階適用し、journalctl \-u streamlit-kiosk.service \-n 50でPermission deniedやOperation not permittedが出ていないかを監査しながら調整する（問題発生時はオーバーライドディレクトリを削除しdaemon-reloadおよびrestartで即時ロールバックできる）。  
なお、DockerやPodmanコンテナ内でsystemdを実行する構成では、ホストとコンテナの名前空間重複によりPrivateNetwork=yesやPrivateUsers=yesが期待通り動作しない場合がある点に留意する。  
---

## **6\. 自動化・継続監査・脱出テストおよび「スキル化」設計ブループリント**

キオスク端末の堅牢化を手動で実施すると、設定漏れや端末間の設定ドリフト（Configuration Drift）が避けられない。手作業で20台を堅牢化すれば仕様が微妙に異なる20台の端末が生まれてしまうため、インフラ構成のコード化（IaC）、定量スコアによる自動監査、および実機での脱出ペネトレーションテストを一体化した再現可能パイプラインこそが「スキル化」の中核となる。  
Ubuntu 24.04 LTS環境におけるCISベンチマークの統制構造（CISGuard集計）、systemd-analyze securityの露出スコア目標、およびAnsible自動化による準拠率改善事例（単一環境検証）を統合した定量リファレンスを以下に示す。

### **Ansibleによる堅牢化自動化と継続的監査パイプライン**

Ubuntu 24.04 LTSのCIS準拠自動化には、Ansible Lockdownプロジェクトの**ansible-lockdown/UBUNTU24-CIS**（要件：Ubuntu 24.04 LTS、ansible-core \>= 2.16.1、community.general、community.crypto、ansible.posix、python3-apt）あるいはコミュニティ保守のdevsec.hardeningコレクションを活用するのが実務標準である。ある実務家の技術ブログによる検証（Ansible Lockdown \+ Wazuh環境）では、手作業で数日を要する堅牢化をPlaybookによって数分で適用し、CIS準拠率を初期状態の48%から75%へ向上させ、さらに短時間の手動調整で81%へ到達させたと報告されている。ただしこれは単一サーバー環境における実測例であり、自動ログインを要するキオスク端末では意図的な例外設定に応じて最終準拠率が変動する点に留意する。  
UBUNTU24-CISロールをキオスク端末へ適用する際には、次の3つの安全装置を標準手順に組み込む必要がある。

1. **破壊的変更（Disruptive Controls）の制御**: デフォルトでubtu24cis\_disruption\_high: trueとなっており、PAMプロファイル変更や既存アカウントのパスワード有効期限設定、ログインシェルを持たないアカウントのロック等によりキオスク稼働が阻害され得る。初期検証ではfalseへ切り替えるか、キオスク要件と競合する個別ルール（ubtu24cis\_rule\_\*変数）をgroup\_varsで明示的に上書きする。  
2. **GRUBパスワードの個別検証**: ロール側では誤設定によるシステムロックアウトを防ぐためGRUBパスワード設定がデフォルト無効となっている。必ずステージング実機で通常起動の\--unrestricted動作を検証した上で有効化する。  
3. **ステージング先行パッチ検証**: OSやブラウザのアップデートがキオスクロック設定を意図せず破壊するリスクを避けるため、本番端末への展開前に必ずステージング機でリグレッションテストを通過させる。

構築後および更新後の定量的監査は、役割の異なる4つの監査ツールを組み合わせて多面的に実施する。  
**第一に、**systemd-analyze security streamlit-kiosk.serviceは約50項目のディレクティブを評価し、未設定時の露出スコア9.0以上（UNSAFE）から標準Webサービスの堅牢化目標レンジ4.0〜6.0以下へ低減されていることを定量検証する。  
**第二に、**CISOfyのオープンソース監査ツールLynisはエージェントレスで迅速にOS全体のハードニング指数と改善提案（systemd-analyze security実行推奨を含む）を提示するため、変更前後のベースライン計測に適している。  
**第三に、**UBUNTU24-CIS-Auditが採用するSyver（従来のGossを置き換える署名付きフォーク）はPlaybookで有効化したCIS変数と連動し、設定ファイルと稼働中システムの双方から設定ドリフトを軽量監査する。  
**第四に、**auditdとrsyslog（またはWazuh等のSIEM）を連携させ、不正USB接続、認証失敗、プロセス異常再起動を集中監視する体制を構築する。

### **出荷前キオスク脱出ペネトレーションテスト・チェックリスト**

設定の有効性は攻撃者視点での実機検証によって初めて担保される。端末配備前の必須ゲートとして、以下の7領域を実機で検証する。

1. **キーボードコード脱出テスト**: Ctrl+Alt+F1–F6、Ctrl+Alt+T、Superキー、Alt+Tab、Alt+F4、Ctrl+Alt+Backspace、Ctrl+Alt+Del、Alt+PrtSc+R/E/I/S/U/B（Magic SysRq）、およびShift5回連打等のアクセシビリティショートカットを押下し、シェル・メニュー・TTY・強制再起動が一切発動しないことを確認する。  
2. **ブート・電源断介入テスト**: 起動中にUEFIメニューおよびブート選択がパスワード保護されていること、GRUB画面でe・c・リカバリーモード選択が認証を要求すること、さらに強制電源断後の再起動で通常キオスク画面へ無人復帰し復元ダイアログが出ないことを確認する。  
3. **ブラウザ機能脱出テスト**: F12/Ctrl+Shift+I（DevTools）、Ctrl+P（印刷）、Ctrl+S（保存）、Ctrl+O（ファイルを開く）、Ctrl+T/N/L/U、右クリックメニュー、リンクのドラッグ＆ドロップを試行し、すべて遮断されることを確認する。  
4. **ダイアログ・URIスキームテスト**: 画面操作からOSファイル選択ダイアログが一切開かないこと（AllowFileSelectionDialogs: false）、およびfile:///etc/passwd、chrome://settings、view-source:への遷移がブロックされることを確認する。  
5. **物理USB・BadUSB挿入テスト**: 未登録のUSBストレージ（08:06:50）および未登録USBキーボード（03:01:01）を挿入し、USBGuardが即座に拒否（reject/block）し監視ログへ記録することを確認する。  
6. **Streamlit情報漏洩・セッション衛生テスト**: 異常入力時にスタックトレースが表示されないこと（showErrorDetails="none"）、右上メニューに開発者オプションが出ないこと、一定時間無操作後に前利用者の入力状態が完全消去されることを確認する。  
7. **事後侵害・ローカル権限監査**: 管理SSHからlsof \-i（またはss）で不要なリスニングポートがないこと、find / \-uid 0 \-perm \-4000で不審なSUIDバイナリがないこと、snapdがCVE-2026-8933修正済みであること、およびkioskユーザーとstreamlit-svcユーザーが相互の機密ファイルへアクセス不能であることを検証する。

### **「スキル化」のためのモジュール設計ブループリント**

ここまでに整理した原則・設定・検証手順を、チーム標準や自動化エージェントが再利用できる「Ubuntu・Streamlitキオスク構築スキル」としてパッケージ化する際は、以下の5つの独立モジュールへ分解して管理するのが最も保守性が高い。

| スキルモジュール名 | 入力パラメータ（変数） | 生成・適用する主要成果物 | 完了判定ゲート（自動・手動検証） |
| :---- | :---- | :---- | :---- |
| **M1. Architecture & Threat Selector** | 設置環境（無人/監視下）、通信形態（LAN/Air-gap）、GPU・タッチ機器仕様、データ機密区分 | Waylandスタック選定（Ubuntu Frame / GNOME Kiosk / Cage）、パーティション設計書、例外承認済み脅威モデル | 信頼境界図の確定、X11回避可否の判定、LUKS2/TPM2のPCR方針決定 |
| **M2. OS & Hardware Hardening Role** | UEFI/GRUBパスワードハッシュ、認可USBリスト、管理SSH許可CIDR、OverlayFS設定 | Ansible Playbook（UBUNTU24-CISカスタマイズ）、/etc/grub.d/、/etc/usbguard/rules.conf、/etc/sysctl.d/99-disable-sysrq.conf、/etc/overlayroot.conf | SyverおよびLynis監査通過、df \-hでoverlayroot確認、USB未認可機器の拒否ログ確認 |
| **M3. Display & Browser Lockdown Profile** | コンポジタ種別、許可URLホワイトリスト、必要Web APIオリジン、アイドルタイムアウト秒数 | gnome-kiosk-script / Ubuntu Frame設定、dconf VT無効化定義、/etc/opt/chrome/policies/managed/kiosk\_policy.json、クラッシュ復元抑止スクリプト | ステージングchrome://policyで全項目OK (mandatory)確認、VT切替およびダイアログ不発確認 |
| **M4. Streamlit Secure Runtime & Sandbox** | アプリパス、バインド設定、メモリ上限（MemoryMax）、永続RWパス、キャッシュTTL | 本番用.streamlit/config.toml、streamlit-kiosk.service（systemdサンドボックス定義）、非特権サービスユーザー定義 | systemd-analyze securityスコア4.0〜6.0以下達成、外部端末からの直接到達不可確認 |
| **M5. Escape Pentest & Lifecycle Ops Kit** | メンテナンス窓スケジュール、オフライン更新方式（apt-offline等） | 7領域キオスク脱出テスト手順書、overlayroot-chrootメンテナンス手順書、リモート監視（auditd/rsyslog）アラート定義 | 全脱出テスト項目PASS、強制電源断後の無人復帰確認、snapd/OSパッチ適用リハーサル完了 |

公的基準と脅威モデリングに立脚した設計判断から、物理・OS・Wayland・Chromium・Streamlitの5層防御、さらには定量監査と実機脱出テストまでをこの5モジュールへ構造化することで、単発の構築ノウハウにとどまらない、監査可能かつ高信頼なUbuntu・Streamlitキオスク構築スキルとして継続的に運用・展開できる。
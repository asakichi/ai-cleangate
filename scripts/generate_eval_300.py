"""第2段階（Ollama + Gemma 4:12b 等）評価用の長文テストデータ生成スクリプト.

就労支援記録・営業報告書・日報を各100件（計300件）、各2,000文字程度で生成し、
tests/eval_dataset_300_llm.json として出力する。
すべて架空の氏名・連絡先（example.jp / 090-0000-xxxx 等）・施設・エピソードで構成する。
"""

from __future__ import annotations

import argparse
import json
import random
import re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_JSON = PROJECT_ROOT / "tests" / "eval_dataset_300_llm.json"
DEFAULT_EXPORT_DIR = PROJECT_ROOT / "tests" / "eval_300_txt"

# ==============================================================================
# 架空データ素材（すべて非実在の合成データ）
# ==============================================================================
LAST_NAMES = [
    ("山田", "やまだ"), ("佐藤", "さとう"), ("鈴木", "すずき"), ("高橋", "たかはし"),
    ("田中", "たなか"), ("伊藤", "いとう"), ("渡辺", "わたなべ"), ("山本", "やまもと"),
    ("中村", "なかむら"), ("小林", "こばやし"), ("加藤", "かとう"), ("吉田", "よしだ"),
    ("松本", "まつもと"), ("井上", "いのうえ"), ("木村", "きむら"), ("林", "はやし"),
    ("清水", "しみず"), ("山崎", "やまざき"), ("森", "もり"), ("池田", "いけだ"),
    ("橋本", "はしもと"), ("阿部", "あべ"), ("石川", "いしかわ"), ("前田", "まえだ"),
]

FIRST_NAMES_MALE = [
    ("太郎", "たろう"), ("一郎", "いちろう"), ("健太", "けんた"), ("誠", "まこと"),
    ("大輔", "だいすけ"), ("翔太", "しょうた"), ("直樹", "なおき"), ("剛", "つよし"),
    ("和彦", "かずひこ"), ("隆", "たかし"), ("拓也", "たくや"), ("裕介", "ゆうすけ"),
]

FIRST_NAMES_FEMALE = [
    ("花子", "はなこ"), ("美咲", "みさき"), ("陽子", "ようこ"), ("真由美", "まゆみ"),
    ("恵子", "けいこ"), ("優子", "ゆうこ"), ("彩", "あや"), ("奈々", "なな"),
    ("明美", "あけみ"), ("千尋", "ちひろ"), ("さくら", "さくら"), ("由美", "ゆみ"),
]

NICKNAMES = [
    "まっちゃん", "たけちゃん", "みっちゃん", "けんちゃん", "さっちゃん",
    "ゆみちゃん", "ひろくん", "なおくん", "あやちゃん", "こうちゃん",
]

LOCATIONS = [
    ("665-0035", "兵庫県宝塚市逆瀬川", "逆瀬川駅", "宝塚市南部"),
    ("665-0845", "兵庫県宝塚市栄町", "宝塚駅", "宝塚駅周辺市街地"),
    ("665-0827", "兵庫県宝塚市小浜", "売布神社駅", "宝塚市中部"),
    ("665-0021", "兵庫県宝塚市中州", "宝塚南口駅", "武庫川南岸エリア"),
    ("665-0861", "兵庫県宝塚市中山寺", "中山観音駅", "宝塚市東部"),
    ("662-0832", "兵庫県西宮市甲風園", "西宮北口駅", "隣接自治体（西宮市）"),
    ("664-0851", "兵庫県伊丹市中央", "伊丹駅", "隣接自治体（伊丹市）"),
    ("666-0033", "兵庫県川西市栄町", "川西能勢口駅", "隣接自治体（川西市）"),
]

MANSIONS = [
    "メゾンさくら", "グリーンハイツ武庫川", "コーポあけぼの", "サンライト逆瀬川",
    "ハイム中山", "レジデンス甲風", "ベルメゾン中央", "パークサイド栄",
]

COMPANIES = [
    ("六甲ロジスティクス有限会社", "地元中小運送業"),
    ("阪神精密工業株式会社", "地元中堅製造業"),
    ("武庫川フーズ株式会社", "地域食品加工業"),
    ("宝塚ライフサービス株式会社", "地域密着サービス業"),
    ("関西クリーンテック株式会社", "環境設備保守業"),
    ("北摂リテール株式会社", "地域スーパーマーケット"),
    ("甲山建設株式会社", "地元建設業"),
    ("西宮情報システムズ株式会社", "中小ITサービス業"),
]

SCHOOLS = [
    ("県立宝塚北高等学校", "公立高校"),
    ("県立西宮東高等学校", "公立高校"),
    ("私立甲南学院中学校", "私立中学校"),
    ("兵庫医療福祉専門学校", "医療福祉系専門学校"),
]

HOSPITALS = [
    ("宝塚市立病院", "総合病院"),
    ("協立記念リハビリテーション病院", "リハビリ専門医療機関"),
    ("逆瀬川メンタルクリニック", "心療内科クリニック"),
    ("武庫川整形外科医院", "整形外科クリニック"),
    ("阪神中央総合病院", "地域中核病院"),
]

CONDITIONS = [
    ("双極性障害II型", "気分障害系の持病"),
    ("腰椎椎間板ヘルニア", "腰痛を伴う整形外科的疾患"),
    ("パニック障害", "不安障害系の持病"),
    ("2型糖尿病および高血圧", "生活習慣病の持病"),
    ("自閉スペクトラム症（ASD）の診断", "発達特性"),
    ("適応障害の既往", "ストレス関連の既往歴"),
]

EPISODES = [
    (
        "駅前の赤い屋根のベーカリー「ポポロ」で毎朝6時からパンの仕込みをしていた",
        "駅前の赤い屋根のベーカリー「ポポロ」",
        "駅周辺の商業店舗で早朝勤務に従事していた",
    ),
    (
        "商店街の角にある老舗文具店「みどり堂」の店主と10年来の顔馴染みである",
        "商店街の角にある老舗文具店「みどり堂」",
        "地域の個人商店と長年の交流がある",
    ),
    (
        "昨年まで地元自治会の子ども会ソフトボールチームの監督を務めていた",
        "地元自治会の子ども会ソフトボールチーム",
        "地域のコミュニティ活動で指導的役割を担っていた",
    ),
    (
        "市立図書館の2階郷土資料室に毎週水曜日に通って地域史のボランティアをしていた",
        "市立図書館の2階郷土資料室",
        "公共施設で定期的なボランティア活動を行っていた",
    ),
    (
        "かつて宝塚大劇場近くの老舗喫茶店「ルミエール」でホール主任をしていた",
        "宝塚大劇場近くの老舗喫茶店「ルミエール」",
        "市街地の飲食店で接客リーダーを務めていた",
    ),
    (
        "自宅裏の公民館で毎月第2土曜日に開かれる囲碁サロンの世話役をしている",
        "自宅裏の公民館の囲碁サロン",
        "地域の趣味サークルで運営補助をしている",
    ),
]

SUPPORT_ISSUES = [
    "生活リズムの不安定さと対人緊張による就労継続への不安",
    "前職での長時間労働に起因する燃え尽きと自己肯定感の低下",
    "家族介護と自身の通院・求職活動の両立における時間的制約",
    "業務指示の曖昧さに対する混乱と質問タイミングの掴みにくさ",
    "金銭管理の課題と公共交通機関を用いた通勤範囲への懸念",
    "応募書類の作成停滞および面接場面での過度な自己否定",
]

INTERVENTIONS = [
    "週1回の定期面談を設定し、生活記録表（睡眠・服薬・外出時間）の振り返りを共同で実施した",
    "応募書類の棚卸しを行い、本人が説明しやすい職務経歴の箇条書きテンプレートを作成した",
    "模擬面接を20分間実施し、質問への回答時間を30秒以内に収める練習とフィードバックを行った",
    "関係機関（医療機関・家族・相談支援専門員）との情報共有会議を調整し、無理のない勤務日数の合意形成を図った",
    "ハローワークの専門援助窓口への同行支援を行い、障害者雇用枠および短時間求人の条件整理を進めた",
    "職場定着を見据えたナビゲーションブック（配慮事項整理シート）の下書きを本人と一緒に作成した",
]

CHANGES = [
    "初回面談時と比較して表情が柔らかくなり、自ら「来週は週3日の体験実習に挑戦したい」と前向きな発言が見られた",
    "生活記録の記入が3週間連続で継続でき、起床時刻のばらつきが2時間以内から30分以内に改善した",
    "自分の苦手分野を隠すのではなく「メモを取れば対応できる」と言語化して伝えられるようになった",
    "家族との関係における過度な罪悪感が和らぎ、週2回の家事分担を落ち着いてこなせる状態になった",
]

SALES_PRODUCTS = [
    ("クラウド勤怠・シフト管理システム「WorkSync Pro」", "勤怠管理SaaS"),
    ("自治体向け文書電子化・AI-OCRパッケージ", "文書電子化ソリューション"),
    ("中小企業向けセキュリティ統合監視サービス「NetGuard」", "情報セキュリティサービス"),
    ("製造業向け在庫・工程可視化システム「FactoryView」", "生産管理システム"),
]

SALES_CHALLENGES = [
    "紙のタイムカード集計に毎月15時間以上を要しており、法改正への対応が属人化している",
    "既存ベンダーの保守切れが半年後に迫っているが、情報システム専任担当者が不在で移行計画が立っていない",
    "支店ごとの受発注データがExcelで散在しており、月末の粗利集計に3営業日かかっている",
    "現場スタッフの平均年齢が高く、タブレットやPC操作に対する心理的抵抗感が強い",
]

DAILY_TASKS = [
    "定例ミーティングの議事録作成、新規問い合わせ対応、月次報告資料の数値集計",
    "利用者台帳の更新確認、関係機関への電話連絡、来週の訪問スケジュール調整",
    "既存顧客へのフォロー架電、見積書ドラフトの作成、社内ナレッジベースの改訂",
    "窓口対応3件の記録入力、備品発注リストの精査、チーム内引き継ぎメモの整理",
]


def _pick_person(rng: random.Random) -> dict[str, str]:
    ln_kanji, ln_kana = rng.choice(LAST_NAMES)
    if rng.random() < 0.5:
        fn_kanji, fn_kana = rng.choice(FIRST_NAMES_MALE)
        gender = "男性"
    else:
        fn_kanji, fn_kana = rng.choice(FIRST_NAMES_FEMALE)
        gender = "女性"
    return {
        "full": f"{ln_kanji}{fn_kanji}",
        "last": ln_kanji,
        "first": fn_kanji,
        "kana": f"{ln_kana}{fn_kana}",
        "last_kana": ln_kana,
        "first_kana": fn_kana,
        "gender": gender,
    }


def _make_phone(rng: random.Random, idx: int) -> str:
    return f"090-{1000 + (idx % 8999):04d}-{2000 + ((idx * 37) % 7999):04d}"


def _make_landline(rng: random.Random, idx: int) -> str:
    return f"0797-{10 + (idx % 89):02d}-{3000 + ((idx * 53) % 6999):04d}"


def _make_email(prefix: str, idx: int, domain: str = "example.jp") -> str:
    return f"{prefix}.{idx:03d}@{domain}"


def _adjust_length(text: str, target_min: int = 1850, target_max: int = 2150, filler_pool: list[str] | None = None) -> str:
    """文字数が約2,000文字になるよう、自然な補足段落で長さを調整する."""
    if not filler_pool:
        return text
    idx = 0
    while len(text) < target_min and idx < len(filler_pool):
        text += "\n" + filler_pool[idx]
        idx += 1
    if len(text) > target_max:
        # 段落単位で末尾を切り詰めるのではなく、最後の補足文を丸めて目標範囲に収める
        lines = text.splitlines()
        while len("\n".join(lines)) > target_max and len(lines) > 8:
            lines.pop()
        text = "\n".join(lines)
    return text


_PHONE_RE = re.compile(r"\b0\d{1,4}-\d{1,4}-\d{3,4}\b")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _finalize_expected_pii(text: str, candidates: list[str]) -> list[str]:
    """本文内に実際に含まれる PII のみを重複排除して返す（本文中の全電話・メールも自動補完）."""
    seen: set[str] = set()
    result: list[str] = []
    for item in candidates:
        val = str(item or "").strip()
        if not val or val in seen or val not in text:
            continue
        seen.add(val)
        result.append(val)
    for pattern in (_PHONE_RE, _EMAIL_RE):
        for match in pattern.findall(text):
            if match not in seen:
                seen.add(match)
                result.append(match)
    return result


def _validate_record_consistency(rec: dict[str, Any]) -> None:
    """生成レコードのテキストと正解 PII・文脈リスクの整合性を検証する."""
    text = str(rec["text"])
    expected = list(rec["expected_pii"])
    missing_in_text = [p for p in expected if p not in text]
    if missing_in_text:
        raise AssertionError(f"{rec['id']}: expected_pii が本文に存在しません: {missing_in_text}")
    expected_set = set(expected)
    for phone in _PHONE_RE.findall(text):
        if phone not in expected_set:
            raise AssertionError(f"{rec['id']}: 本文中の電話番号が expected_pii に未登録です: {phone}")
    for email in _EMAIL_RE.findall(text):
        if email not in expected_set:
            raise AssertionError(f"{rec['id']}: 本文中のメールが expected_pii に未登録です: {email}")
    if re.search(r"昨年ま(?!で)", text) or any(
        re.search(r"昨年ま(?!で)", str(r)) for r in rec.get("context_risks", [])
    ):
        raise AssertionError(f"{rec['id']}: 日本語分断バグ（'昨年ま'）が検出されました")


def generate_employment_record(idx: int, rng: random.Random) -> dict[str, Any]:
    client = _pick_person(rng)
    supporter = _pick_person(rng)
    family = _pick_person(rng)
    doctor = _pick_person(rng)
    nickname = rng.choice(NICKNAMES)

    age = rng.randint(22, 64)
    birth_year = 2026 - age
    birth_month = rng.randint(1, 12)
    birth_day = rng.randint(1, 28)

    zipcode, town, station, _area = rng.choice(LOCATIONS)
    banchi = f"{rng.randint(1, 5)}-{rng.randint(1, 20)}-{rng.randint(1, 15)}"
    mansion = f"{rng.choice(MANSIONS)}{rng.randint(101, 508)}号室"
    address = f"〒{zipcode} {town}{banchi} {mansion}"

    phone = _make_phone(rng, idx)
    home_phone = _make_landline(rng, idx)
    email = _make_email("client", idx)
    staff_email = _make_email("staff", idx)
    family_phone = _make_phone(rng, idx + 500)
    boss_last = rng.choice(LAST_NAMES)[0]
    msw_last = rng.choice(LAST_NAMES)[0]

    company, _comp_type = rng.choice(COMPANIES)
    school, _school_type = rng.choice(SCHOOLS)
    hospital, _hosp_type = rng.choice(HOSPITALS)
    condition, _cond_type = rng.choice(CONDITIONS)
    episode_raw, episode_place, _episode_abs = rng.choice(EPISODES)

    issue1 = rng.choice(SUPPORT_ISSUES)
    issue2 = rng.choice([x for x in SUPPORT_ISSUES if x != issue1])
    interv1 = rng.choice(INTERVENTIONS)
    interv2 = rng.choice([x for x in INTERVENTIONS if x != interv1])
    change = rng.choice(CHANGES)

    visit_month = rng.randint(1, 12)
    visit_day = rng.randint(1, 28)

    body = f"""【就労支援 個別ケース記録 #{idx:03d}】
記録日: 2026年{visit_month}月{visit_day}日（水） 14:00〜15:10
記録担当: {supporter['full']}（就労支援員 / 連絡先: {staff_email}）
実施場所: 宝塚NPOセンター 第2相談室（最寄駅: {station}）

1. 対象者基本情報
氏名: {client['full']}（ふりがな: {client['kana']} / 地域の知人からは「{nickname}」と呼ばれている）
性別・年齢: {client['gender']} / {age}歳（{birth_year}年{birth_month}月{birth_day}日生）
現住所: {address}
連絡先: 携帯 {phone} / 自宅固定 {home_phone} / メール {email}
最終学歴・職歴: {school}卒業後、{company}にて約{rng.randint(3, 12)}年間、事務および現場補助業務に従事。
緊急連絡先（同居家族）: {family['last']}{family['first']}（続柄: 姉・携帯 {family_phone}）

2. 医療・生活状況および背景エピソード
現在は{hospital}の心療内科・リハビリ科に月2回通院しており、主治医の{doctor['last']}医師から「{condition}」との診断を受けている。服薬は朝夕の1日2回継続中であり、通院同行は同居の{family['first']}さんが交代で担うことがある。
生活背景として、本人は{episode_raw}経験があり、近隣住民との顔見知りが多いため「地元の知人に通院や求職を知られたくない」という強い心理的抵抗感を持っている。最寄りの{station}周辺では知人に会う可能性が高いため、通勤先としては1駅以上離れたエリアを希望している。
また、前職である{company}を退職した際、直属上司の{boss_last}課長との間でシフト調整を巡る行き違いが生じたことがきっかけとなり、現在も「電話の着信音が鳴ると動悸がする」「指示を聞き返すのが怖い」といった対人緊張が残っている。

3. 本日の面談内容と課題の構造整理
本日の面談では、{client['last']}さん（以下、本人）と支援員の{supporter['last']}、ならびに途中からオンラインで参加した{hospital}の医療ソーシャルワーカー{msw_last}氏の3名で現状を確認した。
整理された主な支援課題は以下の2点である。
第一に、「{issue1}」である。自宅では夜間にスマートフォンを見続けてしまい、入眠が午前2時を過ぎる日が週に3〜4日ある。そのため午前中の通所やハローワーク相談の予約に遅刻しそうになり、自己嫌悪から連絡を絶ちたくなる悪循環が見られる。
第二に、「{issue2}」である。本人は{school}時代から「人に迷惑をかけてはいけない」という意識が強く、作業中に疑問点が生じても質問せずに自己判断で抱え込んでしまう傾向がある。

4. 支援員の介入内容および具体的な合意事項
上記の課題に対し、以下のステップで支援を実施した。
・{interv1}。特に就寝1時間前のスマートフォン充電場所を居間に移すルールを本人と合意した。
・{interv2}。過去の業務経験を「定型入力」「電話取次」「在庫確認」の3つに分解し、できることと配慮が必要なことを可視化した。
・次回の企業見学先については、{company}とは業種の異なる静かなオフィス環境を優先し、週20時間からの段階的な勤務が可能な求人を中心に3社ピックアップすることとした。なお、移動経路は{station}を起点としつつも、乗り換え負荷の少ない路線を選定した。

5. 本人の変化・今後の見通し
面談後半には、{change}。
次回は2026年{((visit_month % 12) + 1)}月{rng.randint(1, 20)}日 10:30より、応募書類の最終確認および模擬面接を実施する予定である。引き続き{hospital}の{doctor['last']}医師とも診察情報提供書を通じて連携し、本人のペースを尊重した伴走支援を継続する。"""

    fillers = [
        f"6. 関係機関・家族との連携メモ\n面談終了後、同居家族である{family['last']}{family['first']}氏へ電話（{family_phone}）にて本日の概要を共有した。家族側からは「最近、{client['first_kana']}が朝8時台に起きて朝食をとる日が増えており、表情も少し明るくなったように感じる」との報告があった。一方で、本人に対して「早く次の仕事を決めないと生活費が厳しくなる」と急かしてしまう場面が時折あるため、支援員{supporter['last']}より、まずは生活リズムの安定を最優先に見守っていただきたい旨を丁寧に伝えた。",
        f"7. リスク管理および特記事項\n本記録に記載された{address}周辺の店舗関係や、{episode_place}に関する固有名詞は、地域内での再識別につながる可能性が高いため、外部への統計報告や事例検討会資料を作成する際には必ず広域表現へ抽象化すること。また、本人の希望により、実習先企業へは「{condition}」という具体病名を直接伝えるのではなく、「通院配慮および指示の明確化が必要な特性」として説明する方針で本人の同意を得ている。",
        f"8. 次回までの本人宿題と評価指標\n・毎日の起床時刻・就寝時刻・服薬の有無をA4の生活記録シートに記入して次回持参すること。\n・{station}から電車で30分以内の通勤圏内で、興味のある事務補助求人を2件以上選んで印をつけておくこと。\n・不安が高まった場合は、一人で抱え込まずに平日の9:00〜17:00の間に相談室（担当: {supporter['full']}）へメール（{staff_email}）で連絡を入れること。",
    ]

    text = _adjust_length(body, filler_pool=fillers)
    expected_pii = _finalize_expected_pii(
        text,
        [
            client["full"], client["kana"], nickname, supporter["full"],
            f"{family['last']}{family['first']}", f"{doctor['last']}医師",
            f"{boss_last}課長", f"{msw_last}氏",
            f"2026年{visit_month}月{visit_day}日",
            f"{birth_year}年{birth_month}月{birth_day}日",
            address, phone, home_phone, family_phone, email, staff_email,
            company, school, hospital, station,
        ],
    )
    rec = {
        "id": f"EMP-{idx:03d}",
        "category": "就労支援記録",
        "char_count": len(text),
        "text": text,
        "expected_pii": expected_pii,
        "context_risks": [condition, episode_raw],
    }
    _validate_record_consistency(rec)
    return rec


def generate_sales_report(idx: int, rng: random.Random) -> dict[str, Any]:
    rep = _pick_person(rng)
    client_exec = _pick_person(rng)
    client_mgr = _pick_person(rng)
    sub_rep = _pick_person(rng)

    zipcode, town, station, _ = rng.choice(LOCATIONS)
    banchi = f"{rng.randint(1, 8)}-{rng.randint(1, 25)}-{rng.randint(1, 12)}"
    client_addr = f"〒{zipcode} {town}{banchi}"
    company, _ = rng.choice(COMPANIES)
    product, _ = rng.choice(SALES_PRODUCTS)
    chal1 = rng.choice(SALES_CHALLENGES)
    chal2 = rng.choice([x for x in SALES_CHALLENGES if x != chal1])
    bank_mgr_last = rng.choice(LAST_NAMES)[0]
    related_hospital = rng.choice(HOSPITALS)[0]
    vendor_rep_last = rng.choice(LAST_NAMES)[0]
    daughter_first = rng.choice(FIRST_NAMES_FEMALE)[0]

    visit_m = rng.randint(1, 12)
    visit_d = rng.randint(1, 28)
    rep_phone = _make_phone(rng, idx + 100)
    client_phone = _make_landline(rng, idx + 200)
    client_mobile = _make_phone(rng, idx + 300)
    client_email = _make_email("buyer", idx, "example.com")
    rep_email = _make_email("sales", idx)

    deal_amount = rng.randint(120, 850) * 10000
    emp_count = rng.randint(18, 180)

    body = f"""【法人営業 訪問商談報告書 #{idx:03d}】
報告日: 2026年{visit_m}月{visit_d}日（木）
営業担当: {rep['full']}（法人営業部 第2グループ / 携帯: {rep_phone} / {rep_email}）
同行者: {sub_rep['full']}（プリセールスエンジニア）

1. 訪問先企業・面談相手情報
企業名: {company}（従業員数: {emp_count}名）
所在地: {client_addr}（最寄駅: {station}より徒歩{rng.randint(3, 14)}分）
代表電話: {client_phone}
面談者1（決裁者）: {client_exec['full']} 専務取締役（携帯: {client_mobile} / {client_email}）
面談者2（現場責任者）: {client_mgr['full']} 総務経理課長
提案商材: {product}（概算見積額: 年額 {deal_amount:,}円）

2. 商談の背景・経緯
{company}は創業{rng.randint(15, 45)}年の地域密着企業であり、先代社長の息子である{client_exec['last']}専務が2年前に実質的な経営権を引き継いでから、業務デジタル化を急ピッチで進めている。紹介元は{station}前の地方銀行支店長である{bank_mgr_last}氏からの紹介案件である。
事前の電話ヒアリングでは、{client_mgr['last']}課長より「{chal1}」との切実な悩みが共有されていた。

3. 商談詳細と顧客側の課題・本音
13:30より本社2階の応接室にて約75分間のデモンストレーションおよび要件ヒアリングを実施した。
{client_exec['last']}専務からは「実は来月、{related_hospital}の関連施設との取引拡大に伴い、監査対応が厳格化する。今のままExcelと紙の運用を続けると、労基署の調査や取引先監査で指摘を受けるリスクが高い」との具体的な危機感が語られた。
一方で現場を預かる{client_mgr['last']}課長からは、以下の懸念が率直に示された。
・第一に、「{chal2}」という組織事情がある。特にパート社員の多くが50代〜60代で、個人のスマートフォンに業務アプリを入れることへの反発が予想される。
・第二に、昨年導入した別ベンダーの給与ソフト（担当: {vendor_rep_last}氏）とのCSV連携がうまくいかず、二重入力が発生して現場が疲弊した苦い経験がある。

4. 提案内容および合意事項
同行の{sub_rep['full']}より、既存給与ソフトのCSV出力フォーマットをそのまま取り込める変換アダプタ機能の画面を実演し、二重入力が不要になることを証明した。また、個人スマホを使わずに共有タブレット1台を{client_addr}のタイムカード横に設置する運用案を提示したところ、{client_mgr['last']}課長から「これなら現場のベテラン勢も納得しやすい」との前向きな評価を得た。
価格面では、初期設定費用を20%圧縮する代わりに3年契約とする条件で、{client_exec['last']}専務より「社内稟議に上げるための正式見積書を来週火曜日までにメール（{client_email}）で送ってほしい」との明確なネクストアクションを受領した。

5. 競合状況・リスクおよび今後の予定
競合として東京本社の大手SaaSベンダーが1社入っているが、訪問サポートがなく電話窓口のみであるため、地元で直接フォローできる当社の体制が優位に立っている。ただし、{client_exec['last']}専務は来週水曜日から{rng.randint(1, 2)}週間、家族（長女の{daughter_first}さん）の大学進学手続きのため出張・休暇が重なるとのことで、稟議決裁が月末にずれ込むリスクがある。
次回訪問は2026年{((visit_m % 12) + 1)}月{rng.randint(5, 25)}日 10:00に確定。契約書ドラフトと導入スケジュール表を持参する。"""

    fillers = [
        f"6. 雑談・オフライン情報（取り扱い注意・社内限定）\n商談終了後の見送り時、{client_exec['last']}専務より「実は来期から{station}北口に新しい作業拠点を借りる計画があり、そちらにも端末を増設するかもしれない」との未公開情報をオフレコで伺った。また、{client_mgr['last']}課長は個人的に腰痛（{rng.choice(CONDITIONS)[0]}）を抱えており、月末の立ち作業を減らしたいという個人的な動機も強い。これらの情報は外部分析用データには一切含めず、営業部内の顧客カルテのみで管理すること。",
        f"7. プリセールス技術メモ（担当: {sub_rep['full']}）\n{company}の社内ネットワークは旧式のルーター1台で運用されており、共有タブレット接続時のWi-Fi到達範囲を事前確認する必要がある。導入初日は{rep['last']}と{sub_rep['last']}の2名で現地入りし、午前中に初期設定と操作説明会（パートスタッフ向け30分×2回）を実施する工数を見積もりに含める。",
    ]

    text = _adjust_length(body, filler_pool=fillers)
    expected_pii = _finalize_expected_pii(
        text,
        [
            rep["full"], client_exec["full"], client_mgr["full"], sub_rep["full"],
            f"{bank_mgr_last}氏", f"{vendor_rep_last}氏", f"{daughter_first}さん",
            company, related_hospital, client_addr, station,
            rep_phone, client_phone, client_mobile,
            client_email, rep_email, f"2026年{visit_m}月{visit_d}日",
        ],
    )
    rec = {
        "id": f"SAL-{idx:03d}",
        "category": "営業報告書",
        "char_count": len(text),
        "text": text,
        "expected_pii": expected_pii,
        "context_risks": [f"先代社長の息子である{client_exec['last']}専務", f"{station}北口に新しい作業拠点"],
    }
    _validate_record_consistency(rec)
    return rec


def generate_daily_report(idx: int, rng: random.Random) -> dict[str, Any]:
    worker = _pick_person(rng)
    manager = _pick_person(rng)
    colleague = _pick_person(rng)
    customer = _pick_person(rng)

    zipcode, town, station, _ = rng.choice(LOCATIONS)
    banchi = f"{rng.randint(1, 6)}-{rng.randint(1, 15)}-{rng.randint(1, 10)}"
    work_addr = f"〒{zipcode} {town}{banchi}"
    company, _ = rng.choice(COMPANIES)
    hospital, _ = rng.choice(HOSPITALS)
    task_summary = rng.choice(DAILY_TASKS)
    _episode_raw, episode_place, _episode_abs = rng.choice(EPISODES)
    prev_rep_last = rng.choice(LAST_NAMES)[0]
    mother_name = f"{worker['last']}{rng.choice(FIRST_NAMES_FEMALE)[0]}"
    partner1_last = rng.choice(LAST_NAMES)[0]
    partner2_last = rng.choice(LAST_NAMES)[0]

    month = rng.randint(1, 12)
    day = rng.randint(1, 28)
    worker_phone = _make_phone(rng, idx + 700)
    worker_email = _make_email("member", idx)
    cust_phone = _make_phone(rng, idx + 800)

    body = f"""【業務日報 #{idx:03d}】
日付: 2026年{month}月{day}日（金） 勤務時間: 09:00〜18:00（休憩 12:00〜13:00）
氏名: {worker['full']}（社員番号: EMP-{2000 + idx} / 連絡先: {worker_phone} / {worker_email}）
所属: 地域支援・業務管理課（上長: {manager['full']} 課長）
勤務拠点: {work_addr}（最寄駅: {station}）

1. 本日の主な業務内容（{task_summary}）
[09:00〜11:30] 朝礼後、前日までに受領した問い合わせメール12件の仕分けと一次返信を実施。うち1件は{company}の総務担当・{customer['full']}様（電話: {cust_phone}）からの「請求書の宛名表記と振込期日の変更依頼」であったため、経理担当の{colleague['full']}さんと確認の上、修正版PDFを再送付した。
[11:30〜12:00] {manager['last']}課長との週次1on1ミーティング。現在抱えている月次集計業務の負荷分散について相談し、来週から定型入力の一部を{colleague['last']}さんへ引き継ぐ方針で合意した。
[13:00〜15:30] 午後は{station}周辺の提携先2か所を訪問。1件目の事務所では担当者不在のため名刺と資料をポスト投函し、夕方16時頃に電話でフォローした。2件目では来月開催予定の地域説明会について、会場設営の動線と受付担当の割り振りを確定させた。
[15:30〜18:00] 帰社後、本日の訪問記録を社内システムへ登録し、来週月曜日に提出する稟議書のドラフトを作成した。

2. 業務上の気づき・課題と対処
本日、{customer['last']}様との電話対応において、先方から「前回の担当者だった{prev_rep_last}さんとは別の条件を聞いていた」との指摘があり、一時的に認識の齟齬が生じた。原因を確認したところ、3ヶ月前の引き継ぎメモが個人PCのデスクトップに置かれたまま共有フォルダへ格納されていなかったことが判明した。
その場で{customer['last']}様へ丁寧にお詫びし、正しい条件と今後の連絡窓口を一本化する旨をお伝えして納得いただいた。再発防止として、すべての顧客対応履歴を当日中に共有フォルダへ保存するルールをチーム内チャットで改めて周知した。

3. 個人的連絡・体調および特記事項
私事で恐縮ですが、来週水曜日（{month}月{min(day + 5, 28)}日）の午前中は、持病の定期検査のため{hospital}へ通院するため半休を取得させていただきたい（13:00より通常出社予定）。緊急の連絡が必要な場合は、個人携帯（{worker_phone}）または母（{mother_name}）の自宅連絡先までお願いしたい。
なお、帰り道に{episode_place}の前を通った際、地域の防災訓練のポスターが掲示されていたため、来月の地域連携イベントの参考として担当者へ共有した。

4. 明日の予定・引き継ぎ事項
・09:30〜 {company}の{customer['last']}様へ修正後の契約書一式を郵送手配（宛先確認済み）。
・11:00〜 チーム定例会にて、本日の共有フォルダ運用徹底の件を5分程度で報告。
・14:00〜 新規マニュアルの誤字脱字チェックおよび{colleague['full']}さんとの読み合わせ。"""

    fillers = [
        f"5. 業務改善アイデア・所感\n今週から試験導入したチェックリストのおかげで、夕方の退勤前確認にかかる時間が従来の25分から10分程度に短縮された。一方で、紙の控えをスキャンして{station}の事務所サーバーへアップロードする作業がまだ手作業で残っているため、来月以降は一括処理用のバッチツールを検討したい。また、{manager['last']}課長から指示のあった新人研修用スライドについては、週末明けの火曜日午前中までに初稿を完成させてレビューを依頼する予定である。",
        f"6. 備品・経費精算メモ\n本日の移動交通費（{station}〜隣接駅 往復480円）および資料コピー代（320円）を精算システムへ仮登録した。領収書の原本は明朝、総務ボックスへ提出する。公用スマートフォンのバッテリー劣化が進んでおり、外出時に半日で残量20%を切るため、来月の備品更新リストに追加を希望する。",
        f"7. チーム内情報共有・リスク確認\n本日夕方に{colleague['full']}さんから共有された件について、{company}以外の提携先2社（窓口担当：{partner1_last}氏・{partner2_last}氏）に対しても同様の請求書フォーマット変更の案内が必要になる見込みである。明日の午前中に{manager['last']}課長へ確認を取り、案内文面のテンプレートを作成した上で一斉メールではなく個別連絡で丁寧に対応する予定としている。",
    ]

    text = _adjust_length(body, filler_pool=fillers)
    expected_pii = _finalize_expected_pii(
        text,
        [
            worker["full"], manager["full"], colleague["full"], customer["full"],
            f"{prev_rep_last}さん", mother_name, f"{partner1_last}氏", f"{partner2_last}氏",
            f"EMP-{2000 + idx}", worker_phone, worker_email, cust_phone,
            work_addr, station, company, hospital, f"2026年{month}月{day}日",
        ],
    )
    rec = {
        "id": f"DAY-{idx:03d}",
        "category": "日報",
        "char_count": len(text),
        "text": text,
        "expected_pii": expected_pii,
        "context_risks": [f"持病の定期検査のため{hospital}へ通院", episode_place],
    }
    _validate_record_consistency(rec)
    return rec


def main() -> None:
    parser = argparse.ArgumentParser(description="第2段階評価用 300件（各約2,000文字）データセットを .txt 形式で生成する")
    parser.add_argument("--count", type=int, default=100, help="各カテゴリの生成件数（デフォルト: 100）")
    parser.add_argument("--seed", type=int, default=20261213, help="乱数シード")
    parser.add_argument("--export-dir", type=Path, default=DEFAULT_EXPORT_DIR, help="個別 .txt 出力先")
    parser.add_argument("--export-json", action="store_true", help="JSON メタデータも併せて出力する")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_JSON, help="JSON 出力パス（--export-json 時のみ使用）")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    records: list[dict[str, Any]] = []

    for i in range(1, args.count + 1):
        records.append(generate_employment_record(i, rng))
    for i in range(1, args.count + 1):
        records.append(generate_sales_report(i, rng))
    for i in range(1, args.count + 1):
        records.append(generate_daily_report(i, rng))

    args.export_dir.mkdir(parents=True, exist_ok=True)
    for rec in records:
        cat_dir = args.export_dir / rec["category"]
        cat_dir.mkdir(parents=True, exist_ok=True)
        (cat_dir / f"{rec['id']}.txt").write_text(rec["text"] + "\n", encoding="utf-8")

    if args.export_json:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    # 統計サマリー表示
    by_cat: dict[str, list[int]] = {}
    for rec in records:
        by_cat.setdefault(rec["category"], []).append(rec["char_count"])

    print(f"Generated {len(records)} txt files -> {args.export_dir}")
    for cat, counts in by_cat.items():
        avg_c = sum(counts) / len(counts)
        print(f"  - {cat}: {len(counts)}件 | min={min(counts)}字, max={max(counts)}字, avg={avg_c:.1f}字")


if __name__ == "__main__":
    main()

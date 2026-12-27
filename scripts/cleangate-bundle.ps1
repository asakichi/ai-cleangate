<#
.SYNOPSIS
    AI CleanGate 評価機・本番機（Ubuntu）向け ホワイトリスト配布アーカイブ作成スクリプト
.EXAMPLE
    .\cleangate-bundle.bat
    .\cleangate-bundle.bat E
    .\cleangate-bundle.bat -WithBenchmarks
    .\cleangate-bundle.bat E -WithBenchmarks
#>
param(
    [Parameter(Position = 0)]
    [string]$Drive = "",
    [string]$OutDir = "",
    [switch]$WithBenchmarks,
    [switch]$Force,
    [switch]$NoWait,
    [switch]$Help
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

if ($Help -or $Drive -in @("-h", "--help", "/?")) {
    Write-Host "=================================================================="
    Write-Host " AI CleanGate 配布アーカイブ作成 (cleangate-bundle)"
    Write-Host "=================================================================="
    Write-Host "使い方:"
    Write-Host "  .\cleangate-bundle.bat                  接続中の USB を自動検出して作成（未挿入時は Enter 待機）"
    Write-Host "  .\cleangate-bundle.bat E                ドライブ文字 (例: E) を指定して作成"
    Write-Host "  .\cleangate-bundle.bat -WithBenchmarks  ベンチマーク一式 (50/300件) も同梱"
    Write-Host "  .\cleangate-bundle.bat -NoWait          USB 未挿入時に待機せず即終了"
    Write-Host "  .\cleangate-bundle.bat -OutDir <path>   任意フォルダへ出力（テスト・検証用）"
    exit 0
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Write-Host "=== AI CleanGate 配布アーカイブ作成（ホワイトリスト方式） ===" -ForegroundColor Cyan
Write-Host "リポジトリ: $RepoRoot"

# 1. 未コミット変更の確認（git archive は HEAD のコミット済み内容のみ固めるため注意喚起）
$dirty = git -C $RepoRoot status --porcelain
if ($dirty -and -not $Force) {
    Write-Host ""
    Write-Host "[注意] 未コミットの変更／未追跡ファイルがあります（アーカイブには HEAD のコミット済み内容のみ含まれます）:" -ForegroundColor Yellow
    $dirty | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
    $ans = Read-Host "このまま HEAD の内容でアーカイブを作成しますか？ [y/N]"
    if ($ans -notmatch '^[yY]$') {
        Write-Host "中断しました。先にコミットしてから再実行してください。"
        exit 1
    }
}

# 2. 出力先フォルダの決定
$updateDir = ""
if ($OutDir) {
    $updateDir = $OutDir
} else {
    $targetLetter = ""
    if ($Drive) {
        $targetLetter = ($Drive -replace '[:\\/]+$', '').ToUpper()
        while (-not (Test-Path "${targetLetter}:\")) {
            if ($NoWait) {
                Write-Host "[ERROR] 指定されたドライブ ${targetLetter}:\ が見つかりません。" -ForegroundColor Red
                exit 1
            }
            Write-Host ""
            Write-Host "[待機中] 指定されたドライブ ${targetLetter}:\ が見つかりません。" -ForegroundColor Yellow
            $null = Read-Host "USB メモリを挿入したら Enter キーを押してください（中止は Ctrl+C）"
        }
    } else {
        $usbVolumes = @(
            Get-Volume |
                Where-Object { $_.DriveType -eq 'Removable' -and $_.DriveLetter -and (Test-Path "$($_.DriveLetter):\") } |
                Sort-Object DriveLetter
        )
        while ($usbVolumes.Count -eq 0) {
            if ($NoWait) {
                Write-Host "[ERROR] リムーバブル USB ドライブが検出されませんでした。" -ForegroundColor Red
                Write-Host "USB メモリを挿してから再実行するか、ドライブ文字を指定してください（例: .\cleangate-bundle.bat E）。"
                exit 1
            }
            Write-Host ""
            Write-Host "[待機中] USB メモリが挿入されていません。" -ForegroundColor Yellow
            $null = Read-Host "USB メモリを挿入したら Enter キーを押してください（中止は Ctrl+C）"
            $usbVolumes = @(
                Get-Volume |
                    Where-Object { $_.DriveType -eq 'Removable' -and $_.DriveLetter -and (Test-Path "$($_.DriveLetter):\") } |
                    Sort-Object DriveLetter
            )
        }
        if ($usbVolumes.Count -eq 1) {
            $v = $usbVolumes[0]
            $targetLetter = [string]$v.DriveLetter
            $label = if ($v.FileSystemLabel) { $v.FileSystemLabel } else { "ラベルなし" }
            Write-Host "検出した USB: ${targetLetter}:\ ($label / $($v.FileSystem))" -ForegroundColor Green
        } else {
            Write-Host "複数の USB ドライブが検出されました。出力先を番号で選んでください:"
            for ($i = 0; $i -lt $usbVolumes.Count; $i++) {
                $v = $usbVolumes[$i]
                $label = if ($v.FileSystemLabel) { $v.FileSystemLabel } else { "ラベルなし" }
                Write-Host "  [$($i + 1)] $($v.DriveLetter):\ ($label / $($v.FileSystem))"
            }
            $pick = Read-Host "番号を入力 (1-$($usbVolumes.Count))"
            $idx = 0
            if (-not [int]::TryParse($pick, [ref]$idx) -or $idx -lt 1 -or $idx -gt $usbVolumes.Count) {
                Write-Host "[ERROR] 無効な選択です。" -ForegroundColor Red
                exit 1
            }
            $targetLetter = [string]$usbVolumes[$idx - 1].DriveLetter
        }
    }
    $updateDir = "${targetLetter}:\UPDATE"
}

New-Item -ItemType Directory -Force -Path $updateDir | Out-Null

# 3. 配布ホワイトリスト（営業資料・スクショ・テンプレート・開発用スクリプトを完全除外）
$releasePaths = @(
    "app.py",
    "pyproject.toml",
    "requirements.txt",
    ".streamlit/config.toml",
    "config/local_dictionary.json",
    "config/plan_policy.json",
    "assets/brand/cleangate-mark.svg",
    "assets/brand/cleangate-app-icon-green.svg",
    "assets/brand/cleangate-app-icon-green-128.png",
    "assets/brand/cleangate-app-icon-green-256.png",
    "src",
    "cleangate-install.sh",
    "scripts/launch-cleangate-ui.sh",
    "scripts/cleangate-power-menu.sh",
    "scripts/install-desktop-shortcuts.sh",
    "scripts/desktop/cleangate-ui.desktop",
    "scripts/desktop/cleangate-shutdown.desktop",
    "scripts/fix-touchpad-permanently.sh",
    "scripts/reload-touchpad.service",
    "scripts/cleangate-airgap.sh",
    "scripts/cleangate-set-time.sh",
    "scripts/setup-clock-helper.sh",
    "scripts/setup-firefox-policy.sh",
    "tests/conftest.py",
    "tests/test_mvp.py",
    "tests/test_dictionary_db.py",
    "tests/test_auth.py",
    "tests/test_audit_log.py",
    "tests/test_clock_guard.py",
    "tests/test_dict_transfer.py",
    "tests/test_bcp_backup.py",
    "tests/test_common.py",
    "tests/test_ui_helpers.py",
    "tests/test_install_acceptance.py",
    "tests/test_ui_app_smoke.py",
    "tests/sample_data/sample_01_consultation.txt",
    "tests/sample_data/sample_02_report.csv",
    "tests/sample_data/sample_03_interview.xlsx",
    "tests/sample_data/sample_04_record.docx",
    "tests/sample_data/sample_05_notice.pdf",
    "tests/sample_data/sample_06_sjis_crlf.txt"
)

$packageMode = "standard"
if ($WithBenchmarks) {
    $packageMode = "with-benchmarks"
    $releasePaths += @(
        "scripts/benchmark_50.py",
        "scripts/benchmark_llm.py",
        "scripts/benchmark_dictionary.py",
        "tests/eval_dataset_50.json",
        "tests/eval_300_txt"
    )
}

# HEAD に全ホワイトリスト項目が存在するか事前検証
$missing = @()
foreach ($p in $releasePaths) {
    $null = git -C $RepoRoot cat-file -e "HEAD:$p" 2>$null
    if ($LASTEXITCODE -ne 0) {
        $missing += $p
    }
}
if ($missing.Count -gt 0) {
    Write-Host "[ERROR] HEAD に存在しないホワイトリスト項目があります:" -ForegroundColor Red
    $missing | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    exit 1
}

# 4. git archive によるクリーンな配布アーカイブ作成
$archiveName = "cleangate-release.tar.gz"
$archivePath = Join-Path $updateDir $archiveName
$shaPath = Join-Path $updateDir "$archiveName.sha256"
$installerPath = Join-Path $updateDir "cleangate-install.sh"
$infoPath = Join-Path $updateDir "RELEASE_INFO.txt"

Write-Host ""
Write-Host "配布アーカイブを作成しています ($packageMode): $archivePath"
$gitArgs = @("-C", $RepoRoot, "archive", "--format=tar.gz", "-o", $archivePath, "HEAD", "--") + $releasePaths
& git @gitArgs
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] git archive の作成に失敗しました。" -ForegroundColor Red
    exit $LASTEXITCODE
}

# 5. SHA-256 チェックサム・インストーラ本体・リリース情報を UTF-8(BOMなし)/LF で出力
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$item = Get-Item $archivePath
$hash = (Get-FileHash -Path $archivePath -Algorithm SHA256).Hash.ToLower()
$sizeKB = [math]::Round($item.Length / 1KB, 1)
$headShort = (git -C $RepoRoot log -1 --oneline)
$headFull = (git -C $RepoRoot rev-parse HEAD)
$builtAt = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss zzz")
$configHeadText = (git -C $RepoRoot show "HEAD:src/config.py") -join "`n"
$appVersion = if ($configHeadText -match 'APP_VERSION\s*=\s*"([^"]+)"') { $Matches[1] } else { "unknown" }
$appBuildNumber = if ($configHeadText -match 'APP_BUILD_NUMBER\s*=\s*"([^"]+)"') { $Matches[1] } else { "unknown" }

# sha256sum -c 互換形式（スペース2つ + LF）
[System.IO.File]::WriteAllText($shaPath, "$hash  $archiveName`n", $utf8NoBom)

# 初回導入／旧方式からの移行用にアーカイブ内の cleangate-install.sh をバイナリ無変換で UPDATE 直下へ同梱
& tar -xzf $archivePath -C $updateDir cleangate-install.sh
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $installerPath)) {
    Write-Host "[ERROR] アーカイブからの cleangate-install.sh 抽出に失敗しました。" -ForegroundColor Red
    exit 1
}

# アーカイブ同梱ファイル一覧を tar -tzf で取得
$archiveEntries = & tar -tzf $archivePath | Where-Object { -not $_.EndsWith("/") }
$fileCount = @($archiveEntries).Count

$infoLines = @(
    "AI CleanGate Release Archive Info",
    "==================================",
    "Version  : $appVersion",
    "Build No : $appBuildNumber",
    "Built At : $builtAt",
    "Mode     : $packageMode",
    "HEAD     : $headFull",
    "Summary  : $headShort",
    "Archive  : $archiveName ($sizeKB KB / $($item.Length) bytes)",
    "SHA-256  : $hash",
    "Files    : $fileCount",
    "",
    "--- Included Files ---"
) + $archiveEntries
[System.IO.File]::WriteAllText($infoPath, (($infoLines -join "`n") + "`n"), $utf8NoBom)

Write-Host ""
Write-Host "[完了] USB 配布アーカイブを作成しました！" -ForegroundColor Green
Write-Host "  出力先   : $updateDir"
Write-Host "  Version  : $appVersion (Build $appBuildNumber)"
Write-Host "  モード   : $packageMode ($fileCount ファイル)"
Write-Host "  サイズ   : $sizeKB KB ($($item.Length) bytes)"
Write-Host "  HEAD     : $headShort"
Write-Host "  SHA-256  : $hash"
Write-Host "  出力構成 : $archiveName / $archiveName.sha256 / cleangate-install.sh / RELEASE_INFO.txt"

$legacyBundle = Join-Path $updateDir "ai-cleangate.bundle"
if (Test-Path $legacyBundle) {
    Write-Host ""
    Write-Host "[参考] 旧方式の $legacyBundle が残っています（不要であれば手動削除できます）。" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "次の手順:" -ForegroundColor Cyan
Write-Host "  1. Windows 側で USB を「安全な取り外し」で抜く"
Write-Host "  2. Ubuntu 評価機へ挿し、端末で以下を実行:"
Write-Host "     【通常の更新】"
Write-Host "       bash ~/ai-cleangate/cleangate-install.sh"
Write-Host "     【初回導入／旧 git bundle 方式からの初回移行】"
Write-Host "       bash /run/media/`$USER/<USB名>/UPDATE/cleangate-install.sh"

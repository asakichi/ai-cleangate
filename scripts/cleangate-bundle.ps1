<#
.SYNOPSIS
    AI CleanGate 評価機・本番機（Ubuntu）向け ホワイトリスト配布アーカイブ作成スクリプト（PowerShell 5.1 / 7.x 両対応）
.EXAMPLE
    .\cleangate-bundle.bat
    .\cleangate-bundle.bat E
    .\cleangate-bundle.bat -WithBenchmarks
    .\cleangate-bundle.bat E -WithBenchmarks
    pwsh -NoProfile -File .\scripts\cleangate-bundle.ps1 -OutDir .\out -Force
#>
#Requires -Version 5.1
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
# PowerShell 7.3+ でネイティブコマンドの非 0 終了が即時例外化しないよう抑制し、$LASTEXITCODE で統一判定する
if (Test-Path -LiteralPath Variable:PSNativeCommandUseErrorActionPreference) {
    $PSNativeCommandUseErrorActionPreference = $false
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
try { [Console]::OutputEncoding = $utf8NoBom } catch { }
$OutputEncoding = $utf8NoBom

function Get-RemovableUsbVolumes {
    <#
    .SYNOPSIS
        PowerShell 5.1 (.NET Framework) / 7.x (.NET) 共通でリムーバブル USB ドライブ一覧を取得する。
    #>
    $results = @()
    foreach ($d in [System.IO.DriveInfo]::GetDrives()) {
        if ($d.DriveType -ne [System.IO.DriveType]::Removable) { continue }
        if (-not $d.IsReady) { continue }
        if ([string]::IsNullOrWhiteSpace($d.Name)) { continue }
        $letter = $d.Name.Substring(0, 1).ToUpperInvariant()
        $label = ""
        $fs = ""
        try { $label = [string]$d.VolumeLabel } catch { }
        try { $fs = [string]$d.DriveFormat } catch { }
        $results += [PSCustomObject]@{
            DriveLetter     = $letter
            FileSystemLabel = $label
            FileSystem      = $fs
        }
    }
    return @($results | Sort-Object DriveLetter)
}

function Wait-ExitEnter {
    <#
    .SYNOPSIS
        実行後のメッセージを確認できるよう Enter キー押下まで待機する。
    #>
    if ($NoWait) { return }
    Write-Host ""
    try {
        $null = Read-Host "終了するには Enter キーを押してください"
    } catch {
        # 非対話入力終端等でも終了コードは維持する
    }
}

$script:ExitCode = 0
$script:SkipFinalPause = $false

function Invoke-BundleMain {
    if ($Help -or $Drive -in @("-h", "--help", "/?")) {
        Write-Host "=================================================================="
        Write-Host " AI CleanGate 配布アーカイブ作成 (cleangate-bundle)"
        Write-Host "=================================================================="
        Write-Host "使い方:"
        Write-Host "  .\cleangate-bundle.bat                  接続中の USB を自動検出して作成（未挿入時は Enter 待機）"
        Write-Host "  .\cleangate-bundle.bat E                ドライブ文字 (例: E) を指定して作成"
        Write-Host "  .\cleangate-bundle.bat -WithBenchmarks  ベンチマーク一式 (50/300件) も同梱"
        Write-Host "  .\cleangate-bundle.bat -NoWait          USB 未挿入時・終了時の Enter 待機をせず即終了"
        Write-Host "  .\cleangate-bundle.bat -OutDir <path>   任意フォルダへ出力（テスト・検証用）"
        $script:SkipFinalPause = $true
        $script:ExitCode = 0
        return
    }

    $RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
    $runtimeEdition = if ($PSVersionTable.PSEdition) { $PSVersionTable.PSEdition } else { "Desktop" }

    Write-Host "=== AI CleanGate 配布アーカイブ作成（ホワイトリスト方式） ===" -ForegroundColor Cyan
    Write-Host "リポジトリ: $RepoRoot"
    Write-Host "実行環境  : PowerShell $($PSVersionTable.PSVersion) ($runtimeEdition)"

    foreach ($cmdName in @("git", "tar")) {
        if (-not (Get-Command -Name $cmdName -ErrorAction SilentlyContinue)) {
            Write-Host "[ERROR] 必要なコマンド '$cmdName' が見つかりません。PATH を確認してください。" -ForegroundColor Red
            $script:ExitCode = 1
            return
        }
    }

    # 1. 未コミット変更の確認（git archive は HEAD のコミット済み内容のみ固めるため注意喚起）
    $dirty = @(& git -C $RepoRoot status --porcelain)
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] git status の実行に失敗しました。" -ForegroundColor Red
        $script:ExitCode = $LASTEXITCODE
        return
    }
    if ($dirty -and -not $Force) {
        Write-Host ""
        Write-Host "[注意] 未コミットの変更／未追跡ファイルがあります（アーカイブには HEAD のコミット済み内容のみ含まれます）:" -ForegroundColor Yellow
        $dirty | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
        $ans = Read-Host "このまま HEAD の内容でアーカイブを作成しますか？ [y/N]"
        if ($ans -notmatch '^[yY]$') {
            Write-Host "中断しました。先にコミットしてから再実行してください。"
            $script:ExitCode = 1
            return
        }
    }

    # 2. 出力先フォルダの決定
    $updateDir = ""
    if ($OutDir) {
        $updateDir = $OutDir
    } else {
        $targetLetter = ""
        if ($Drive) {
            if ($Drive -notmatch '^[A-Za-z](:[/\\]?)?$') {
                Write-Host "[ERROR] ドライブ文字の形式が不正です（例: E または E:）: $Drive" -ForegroundColor Red
                $script:ExitCode = 1
                return
            }
            $targetLetter = ($Drive -replace '[:\\/]+$', '').ToUpper()
            while (-not (Test-Path "${targetLetter}:\")) {
                if ($NoWait) {
                    Write-Host "[ERROR] 指定されたドライブ ${targetLetter}:\ が見つかりません。" -ForegroundColor Red
                    $script:ExitCode = 1
                    return
                }
                Write-Host ""
                Write-Host "[待機中] 指定されたドライブ ${targetLetter}:\ が見つかりません。" -ForegroundColor Yellow
                $null = Read-Host "USB メモリを挿入したら Enter キーを押してください（中止は Ctrl+C）"
            }
        } else {
            $usbVolumes = @(Get-RemovableUsbVolumes)
            while ($usbVolumes.Count -eq 0) {
                if ($NoWait) {
                    Write-Host "[ERROR] リムーバブル USB ドライブが検出されませんでした。" -ForegroundColor Red
                    Write-Host "USB メモリを挿してから再実行するか、ドライブ文字を指定してください（例: .\cleangate-bundle.bat E）。"
                    $script:ExitCode = 1
                    return
                }
                Write-Host ""
                Write-Host "[待機中] USB メモリが挿入されていません。" -ForegroundColor Yellow
                $null = Read-Host "USB メモリを挿入したら Enter キーを押してください（中止は Ctrl+C）"
                $usbVolumes = @(Get-RemovableUsbVolumes)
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
                    $script:ExitCode = 1
                    return
                }
                $targetLetter = [string]$usbVolumes[$idx - 1].DriveLetter
            }
        }
        $updateDir = "${targetLetter}:\UPDATE"
    }

    $createdDir = New-Item -ItemType Directory -Force -Path $updateDir
    $updateDir = (Resolve-Path -LiteralPath $createdDir.FullName).Path

    # 3. 配布ホワイトリスト（営業資料・スクショ・テンプレート・開発用スクリプトを完全除外）
    $releasePaths = @(
        "app.py",
        "pyproject.toml",
        "requirements.txt",
        ".streamlit/config.toml",
        "config/local_dictionary.json",
        "config/plan_policy.json",
        "config/.custom_dict_categories",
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
        "scripts/cleangate-bootkey.sh",
        "scripts/setup-kiosk-autologin.sh",
        "scripts/kiosk-prep-eval.sh",
        "scripts/kiosk/cleangate-privd.py",
        "scripts/kiosk/cleangate-privd.service",
        "scripts/kiosk/cleangate-app.service",
        "scripts/kiosk/lib-kiosk.sh",
        "scripts/kiosk/setup-kiosk-accounts.sh",
        "scripts/kiosk/setup-grub-lock.sh",
        "scripts/kiosk/cleangate-usbguard.sh",
        "scripts/kiosk/setup-usbguard.sh",
        "scripts/kiosk/setup-os-hardening.sh",
        "scripts/kiosk/setup-usb-automount.sh",
        "scripts/kiosk/cleangate-usb.sh",
        "scripts/kiosk/test-kiosk-ime.sh",
        "scripts/kiosk/setup-chrome-policy.sh",
        "scripts/kiosk/setup-gnome-kiosk.sh",
        "scripts/kiosk/setup-kiosk-services.sh",
        "scripts/kiosk/audit-kiosk.sh",
        "scripts/kiosk/cleanup-legacy-eval.sh",
        "scripts/kiosk/setup-kiosk-all.sh",
        "scripts/cleangate-set-time.sh",
        "scripts/setup-clock-helper.sh",
        "scripts/setup-firefox-policy.sh",
        "tests/conftest.py",
        "tests/_script_test_helpers.py",
        "tests/_ui_smoke_driver.py",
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
        "tests/test_custom_dictionary_categories.py",
        "tests/test_bootkey_and_kiosk_scripts.py",
        "tests/test_kiosk_prep_script.py",
        "tests/test_priv_helper.py",
        "tests/test_privd_socket.py",
        "tests/test_kiosk_scripts.py",
        "tests/test_phase1_hardening.py",
        "tests/test_phase2_foundation.py",
        "tests/test_phase3_architecture.py",
        "tests/test_phase4_polish_and_boundaries.py",
        "tests/test_packaging_and_hygiene.py",
        "tests/test_ui_session.py",
        "tests/test_crypto_archive.py",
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
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        foreach ($p in $releasePaths) {
            $null = & git -C $RepoRoot cat-file -e "HEAD:$p" 2>$null
            if ($LASTEXITCODE -ne 0) {
                $missing += $p
            }
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($missing.Count -gt 0) {
        Write-Host "[ERROR] HEAD に存在しないホワイトリスト項目があります:" -ForegroundColor Red
        $missing | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
        $script:ExitCode = 1
        return
    }

    # 4. git archive によるクリーンな配布アーカイブ作成（一時ファイル経由の原子置換で途中破損を防止）
    $archiveName = "cleangate-release.tar.gz"
    $archivePath = Join-Path $updateDir $archiveName
    $shaPath = Join-Path $updateDir "$archiveName.sha256"
    $installerPath = Join-Path $updateDir "cleangate-install.sh"
    $infoPath = Join-Path $updateDir "RELEASE_INFO.txt"
    $stageSuffix = ".tmp.$PID"
    $archiveTmp = "$archivePath$stageSuffix"
    $shaTmp = "$shaPath$stageSuffix"
    $infoTmp = "$infoPath$stageSuffix"
    $stageExtractDir = Join-Path $updateDir ".stage_extract_$PID"

    Write-Host ""
    Write-Host "配布アーカイブを作成しています ($packageMode): $archivePath"
    try {
        $gitArgs = @("-C", $RepoRoot, "archive", "--format=tar.gz", "-o", $archiveTmp, "HEAD", "--") + $releasePaths
        & git @gitArgs
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[ERROR] git archive の作成に失敗しました。" -ForegroundColor Red
            $script:ExitCode = $LASTEXITCODE
            return
        }

        # 5. SHA-256 チェックサム・インストーラ本体・リリース情報を UTF-8(BOMなし)/LF で出力
        $item = Get-Item -LiteralPath $archiveTmp
        $hash = (Get-FileHash -LiteralPath $archiveTmp -Algorithm SHA256).Hash.ToLowerInvariant()
        $sizeKB = [math]::Round($item.Length / 1KB, 1)
        $headShort = [string]((& git -C $RepoRoot -c i18n.logOutputEncoding=utf-8 log -1 --oneline) -join " ").Trim()
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[ERROR] git log の取得に失敗しました。" -ForegroundColor Red
            $script:ExitCode = $LASTEXITCODE
            return
        }
        $headFull = [string]((& git -C $RepoRoot rev-parse HEAD) -join "").Trim()
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[ERROR] git rev-parse の取得に失敗しました。" -ForegroundColor Red
            $script:ExitCode = $LASTEXITCODE
            return
        }
        $builtAt = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss zzz", [System.Globalization.CultureInfo]::InvariantCulture)
        $configHeadText = (& git -C $RepoRoot show "HEAD:src/config.py") -join "`n"
        if ($LASTEXITCODE -ne 0) {
            $configHeadText = ""
        }
        $appVersion = if ($configHeadText -match 'APP_VERSION\s*=\s*"([^"]+)"') { $Matches[1] } else { "unknown" }
        $appBuildNumber = if ($configHeadText -match 'APP_BUILD_NUMBER\s*=\s*"([^"]+)"') { $Matches[1] } else { "unknown" }

        # sha256sum -c 互換形式（スペース2つ + LF）
        [System.IO.File]::WriteAllText($shaTmp, "$hash  $archiveName`n", $utf8NoBom)

        # 初回導入／旧方式からの移行用にアーカイブ内の cleangate-install.sh をバイナリ無変換で抽出
        $null = New-Item -ItemType Directory -Force -Path $stageExtractDir
        & tar -xzf $archiveTmp -C $stageExtractDir cleangate-install.sh
        $installerTmp = Join-Path $stageExtractDir "cleangate-install.sh"
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $installerTmp)) {
            Write-Host "[ERROR] アーカイブからの cleangate-install.sh 抽出に失敗しました。" -ForegroundColor Red
            $script:ExitCode = 1
            return
        }

        # アーカイブ同梱ファイル一覧を tar -tzf で取得
        $archiveEntries = @(& tar -tzf $archiveTmp | Where-Object { $_ -and -not $_.EndsWith("/") })
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[ERROR] アーカイブ一覧の取得（tar -tzf）に失敗しました。" -ForegroundColor Red
            $script:ExitCode = $LASTEXITCODE
            return
        }
        $fileCount = $archiveEntries.Count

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
        [System.IO.File]::WriteAllText($infoTmp, (($infoLines -join "`n") + "`n"), $utf8NoBom)

        # 全生成物の検証完了後に本パスへ原子置換
        Move-Item -LiteralPath $archiveTmp -Destination $archivePath -Force
        Move-Item -LiteralPath $shaTmp -Destination $shaPath -Force
        Move-Item -LiteralPath $installerTmp -Destination $installerPath -Force
        Move-Item -LiteralPath $infoTmp -Destination $infoPath -Force
    } finally {
        foreach ($tmpItem in @($archiveTmp, $shaTmp, $infoTmp, $stageExtractDir)) {
            if (Test-Path -LiteralPath $tmpItem) {
                Remove-Item -LiteralPath $tmpItem -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }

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
    Write-Host "次の手順（キオスク評価機・本番機での更新）:" -ForegroundColor Cyan
    Write-Host "  1. Windows 側でシステム更新用 USB を「安全な取り外し」で抜く"
    Write-Host "  2. 評価機へ保守管理者 (cg-admin) でログインし、システム更新用 USB を挿して端末で以下を実行:"
    Write-Host "     【システム更新用 USB のマウント → インストール → 安全アンマウント】"
    Write-Host "       sudo cleangate-usb mount"
    Write-Host "       sudo bash /opt/ai-cleangate/cleangate-install.sh"
    Write-Host "       cd ~ && sudo cleangate-usb umount"
    Write-Host "  3. 完了表示を確認してシステム更新用 USB を抜き、正鍵 USB へ差し替える"
    Write-Host "  4. キオスク自動ログインを復元して再起動する:"
    Write-Host "       sudo cleangate-exit-maintenance"
    Write-Host "       sudo reboot"
    Write-Host "  ※初回導入・旧環境（cleangate-usb 未導入時）は USB 側インストーラを実行:"
    Write-Host "       sudo bash /run/cleangate-usb/<USB名>/UPDATE/cleangate-install.sh"
    $script:ExitCode = 0
}

try {
    Invoke-BundleMain
} catch {
    Write-Host ""
    Write-Host "[ERROR] 予期しないエラーが発生しました: $($_.Exception.Message)" -ForegroundColor Red
    $script:ExitCode = 1
}

if (-not $NoWait -and -not $script:SkipFinalPause) {
    Wait-ExitEnter
}
exit $script:ExitCode

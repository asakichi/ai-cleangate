<#
.SYNOPSIS
    AI CleanGate 評価機（Ubuntu）向け USB バンドル作成スクリプト
.EXAMPLE
    .\cleangate-bundle.bat
    .\cleangate-bundle.bat E
#>
param(
    [Parameter(Position = 0)]
    [string]$Drive = "",
    [switch]$Help
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

if ($Help -or $Drive -in @("-h", "--help", "/?")) {
    Write-Host "=========================================================="
    Write-Host " AI CleanGate 評価機用 USB バンドル作成 (cleangate-bundle)"
    Write-Host "=========================================================="
    Write-Host "使い方:"
    Write-Host "  .\cleangate-bundle.bat        接続中の USB を自動検出して作成"
    Write-Host "  .\cleangate-bundle.bat E      ドライブ文字 (例: E) を指定して作成"
    exit 0
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Write-Host "=== AI CleanGate 評価機用 USB バンドル作成 ===" -ForegroundColor Cyan
Write-Host "リポジトリ: $RepoRoot"

# 1. 未コミット変更の確認（バンドルにはコミット済み内容のみ入るため注意喚起）
$dirty = git -C $RepoRoot status --porcelain
if ($dirty) {
    Write-Host ""
    Write-Host "[注意] 未コミットの変更／未追跡ファイルがあります（バンドルにはコミット済みの内容のみ含まれます）:" -ForegroundColor Yellow
    $dirty | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
    $ans = Read-Host "このままコミット済みの内容でバンドルを作成しますか？ [y/N]"
    if ($ans -notmatch '^[yY]$') {
        Write-Host "中断しました。先にコミットしてから再実行してください。"
        exit 1
    }
}

# 2. 出力先 USB ドライブの決定
$targetLetter = ""
if ($Drive) {
    $targetLetter = ($Drive -replace '[:\\/]+$', '').ToUpper()
    if (-not (Test-Path "${targetLetter}:\")) {
        Write-Host "[ERROR] 指定されたドライブ ${targetLetter}:\ が見つかりません。" -ForegroundColor Red
        exit 1
    }
} else {
    $usbVolumes = @(Get-Volume | Where-Object { $_.DriveType -eq 'Removable' -and $_.DriveLetter } | Sort-Object DriveLetter)
    if ($usbVolumes.Count -eq 0) {
        Write-Host "[ERROR] リムーバブル USB ドライブが検出されませんでした。" -ForegroundColor Red
        Write-Host "USB メモリを挿してから再実行するか、ドライブ文字を指定してください（例: .\cleangate-bundle.bat E）。"
        exit 1
    } elseif ($usbVolumes.Count -eq 1) {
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

# 3. UPDATE フォルダへ git bundle 作成
$updateDir = "${targetLetter}:\UPDATE"
$bundlePath = Join-Path $updateDir "ai-cleangate.bundle"
New-Item -ItemType Directory -Force -Path $updateDir | Out-Null

Write-Host ""
Write-Host "バンドルを作成しています: $bundlePath"
git -C $RepoRoot bundle create $bundlePath --all
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] git bundle の作成に失敗しました。" -ForegroundColor Red
    exit $LASTEXITCODE
}

# 4. 結果と SHA-256 表示
$item = Get-Item $bundlePath
$hash = (Get-FileHash -Path $bundlePath -Algorithm SHA256).Hash.ToLower()
$sizeMB = [math]::Round($item.Length / 1MB, 2)
$headInfo = git -C $RepoRoot log -1 --oneline

Write-Host ""
Write-Host "[完了] USB バンドルを作成しました！" -ForegroundColor Green
Write-Host "  出力先 : $bundlePath"
Write-Host "  サイズ : $sizeMB MB ($($item.Length) bytes)"
Write-Host "  HEAD   : $headInfo"
Write-Host "  SHA256 : $hash"
Write-Host ""
Write-Host "次の手順:" -ForegroundColor Cyan
Write-Host "  1. Windows 側で USB を「安全な取り外し」で抜く"
Write-Host "  2. Ubuntu 評価機へ挿し、端末で以下を実行:"
Write-Host "       bash ~/ai-cleangate/cleangate-install.sh"

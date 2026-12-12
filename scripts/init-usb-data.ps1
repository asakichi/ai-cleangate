# AI CleanGate: USB メモリ 受渡用フォルダ作成スクリプト (Windows)

Write-Host "=================================================="
Write-Host "  AI CleanGate: USB メモリ 受渡用フォルダ作成"
Write-Host "=================================================="
Write-Host ""
Write-Host "[検出されたリムーバブルドライブ (USB)]"

$usbDrives = [System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Removable' -and $_.IsReady }
if ($usbDrives) {
    $usbDrives | Select-Object @{Name='Drive';Expression={$_.Name.Substring(0,1)}}, VolumeLabel, DriveFormat | Format-Table -AutoSize
} else {
    Write-Host "  (リムーバブルドライブが見つかりません)"
    Write-Host ""
}

$drvInput = Read-Host "フォルダを作成する USB のドライブ文字を入力してください (例: E)"
if ([string]::IsNullOrWhiteSpace($drvInput)) {
    Write-Host "[エラー] ドライブ文字が入力されませんでした。" -ForegroundColor Red
    Read-Host "Enter キーを押して終了してください"
    exit 1
}

$drv = $drvInput.Trim().Substring(0, 1).ToUpper()
$root = "${drv}:\"
if (-not (Test-Path $root)) {
    Write-Host "[エラー] $root が見つかりません。USB が接続されているか確認してください。" -ForegroundColor Red
    Read-Host "Enter キーを押して終了してください"
    exit 1
}

Write-Host ""
Write-Host "${root}DATA\ 配下に以下のフォルダを作成します:"
Write-Host "  - 01_RawData"
Write-Host "  - 04_CleanData"
Write-Host "  - 05_Error_Files"
Write-Host ""

$confirm = Read-Host "よろしいですか？ (Y/N)"
if ($confirm -notin @('Y', 'y')) {
    Write-Host "中止しました。"
    Read-Host "Enter キーを押して終了してください"
    exit 0
}

$folders = @("01_RawData", "04_CleanData", "05_Error_Files")
foreach ($f in $folders) {
    $target = Join-Path "${root}DATA" $f
    New-Item -ItemType Directory -Path $target -Force | Out-Null
}

Write-Host ""
Write-Host "[完了] フォルダの準備ができました:" -ForegroundColor Green
Get-ChildItem -Path "${root}DATA" -Directory | Select-Object -ExpandProperty Name
Write-Host ""
Read-Host "Enter キーを押して終了してください"

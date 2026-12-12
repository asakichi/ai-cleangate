@echo off
chcp 65001 >nul
setlocal

echo ==================================================
echo   AI CleanGate: USB メモリ 受渡用フォルダ作成
echo ==================================================
echo.
echo [検出されたリムーバブルドライブ (USB)]
powershell -NoProfile -Command "Get-Volume | Where-Object { $_.DriveType -eq 'Removable' -and $_.DriveLetter } | Select-Object DriveLetter, FileSystemLabel, FileSystem | Format-Table -AutoSize"

set /p DRV="フォルダを作成する USB のドライブ文字を入力してください (例: E): "
set "DRV=%DRV:~0,1%"

if "%DRV%"=="" (
  echo [エラー] ドライブ文字が入力されませんでした。
  pause
  exit /b 1
)

if not exist "%DRV%:\" (
  echo [エラー] %DRV%:\ が見つかりません。USB が接続されているか確認してください。
  pause
  exit /b 1
)

echo.
echo %DRV%:\DATA\ 配下に以下のフォルダを作成します:
echo   - 01_RawData
echo   - 04_CleanData
echo   - 05_Error_Files
echo.
set /p CONFIRM="よろしいですか？ (Y/N): "
if /i not "%CONFIRM%"=="Y" (
  echo 中止しました。
  pause
  exit /b 0
)

mkdir "%DRV%:\DATA\01_RawData" 2>nul
mkdir "%DRV%:\DATA\04_CleanData" 2>nul
mkdir "%DRV%:\DATA\05_Error_Files" 2>nul

echo.
echo [完了] フォルダの準備ができました:
dir /b "%DRV%:\DATA"
echo.
pause

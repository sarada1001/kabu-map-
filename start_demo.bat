@echo off
rem kabumap 発表用の起動（ダブルクリックで使う）。このファイルは Shift_JIS（cp932）で保存する（UTF-8 だと cmd が読み違える）
rem   1. .venv を有効化
rem   2. uvicorn を別の窓で起動（すでに 8000 番が応答していれば、そのサーバーを使う）
rem   3. 準備ができるまで待つ（トップページとキー1の結果が返るまで。check_demo.py --wait）
rem   4. ブラウザで http://127.0.0.1:8000/?pitch=1 を全画面で開く（F11 で全画面を抜ける）
setlocal
cd /d "%~dp0"
set "URL=http://127.0.0.1:8000/?pitch=1"

if not exist ".venv\Scripts\activate.bat" (
  echo [NG] .venv が見つかりません。%~dp0 で python -m venv .venv を作ってください
  pause
  exit /b 1
)
call ".venv\Scripts\activate.bat"

powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8000/).StatusCode } catch { exit 1 }" > nul 2>&1
if %errorlevel%==0 (
  echo 8000 番ですでにサーバーが動いているので、それを使います
) else (
  echo サーバーを起動します（「kabumap server」の窓は閉じないでください）
  start "kabumap server" cmd /k "call .venv\Scripts\activate.bat && uvicorn api:app --port 8000"
)

echo 準備ができるまで待っています（索引の読み込みに数十秒かかります）...
python check_demo.py --wait
if errorlevel 1 (
  pause
  exit /b 1
)

rem Chrome → Edge → 既定のブラウザ の順に探す。専用のプロファイルで開くので、いつもの Chrome が開いていても全画面になる
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LocalAppData%\Google\Chrome\Application\chrome.exe"
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
set "FLAGS=--start-fullscreen --new-window --no-first-run --no-default-browser-check --autoplay-policy=no-user-gesture-required"

if exist "%CHROME%" (
  start "" "%CHROME%" %FLAGS% --user-data-dir="%TEMP%\kabumap-browser" "%URL%"
) else if exist "%EDGE%" (
  start "" "%EDGE%" %FLAGS% --user-data-dir="%TEMP%\kabumap-browser-edge" "%URL%"
) else (
  start "" "%URL%"
  echo 全画面にするには F11 を押してください
)
echo 開きました：%URL%
timeout /t 3 > nul
endlocal

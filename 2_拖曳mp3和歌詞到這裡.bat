@echo off
chcp 65001 >nul
cd /d "%~dp0"
if "%~1"=="" (
  echo 請把「音檔」和「歌詞 .txt」一起選取，拖曳到這個檔案上；
  echo 也可以直接拖曳一個裝著音檔和歌詞的資料夾。
  echo 結果會存到「輸出」資料夾。
  echo.
  pause
  exit /b
)
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 auto_karaoke.py %*
) else (
  python auto_karaoke.py %*
)
echo.
pause

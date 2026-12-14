@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "LOG=%~dp0install_log.txt"
echo [%date% %time%] install start > "%LOG%"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (
  echo NO_PYTHON >> "%LOG%"
  echo 找不到 Python，請先安裝 Python 3.10～3.13（勾選 Add python.exe to PATH）。
  pause
  exit /b 1
)
echo PY=%PY% >> "%LOG%"
%PY% --version >> "%LOG%" 2>&1
echo 正在安裝需要的 Python 套件，第一次大約 1~3 分鐘，請稍候…
%PY% -m pip install --upgrade pip >> "%LOG%" 2>&1
%PY% -m pip install -r requirements.txt >> "%LOG%" 2>&1
echo PIP_EXIT=%errorlevel% >> "%LOG%"
%PY% -c "import numpy, scipy, soundfile, onnxruntime, sudachipy, sudachidict_core, pykakasi, jaconv, PIL, fontTools; print('IMPORT_OK onnxruntime', onnxruntime.__version__, 'mp3', soundfile.__libsndfile_version__)" >> "%LOG%" 2>&1
findstr /c:"IMPORT_OK" "%LOG%" >nul
if errorlevel 1 (
  echo.
  echo 安裝沒有完成，紀錄在 install_log.txt。
) else (
  echo.
  echo 安裝完成。之後把音檔和歌詞檔一起拖到「2_拖曳mp3和歌詞到這裡.bat」就可以了。
)
echo [%date% %time%] install end >> "%LOG%"
pause

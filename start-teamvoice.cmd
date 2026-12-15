@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto setup
if not exist ".venv\Lib\site-packages\PySide6\QtWidgets.pyd" goto setup
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0teamvoice_gui.py"
exit /b 0
:setup
echo The TeamVoice Sync desktop environment is missing.
echo Run: py -3.9 -m venv .venv
echo Then: .venv\Scripts\python.exe -m pip install -r requirements-gui.txt
pause
exit /b 1

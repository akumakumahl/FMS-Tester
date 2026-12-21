@echo off
REM Build script for Windows
REM Usage: put this file next to fms_mock_tester.py and requirements.txt, double-click to run

python -m pip install -r requirements.txt
python -m PyInstaller --onefile --windowed --name FMS_Tester fms_mock_tester.py

echo.
echo ================================================
echo Build finished. Executable is at dist\FMS_Tester.exe
echo Just send this .exe to other testers, no Python needed on their side.
echo ================================================
pause
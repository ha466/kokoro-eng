@echo off
REM ============================================================
REM  build_exe.bat — Build KokoroTTS.exe with PyInstaller
REM ============================================================
setlocal

echo [*] Installing build dependencies...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install pywebview pyinstaller

echo.
echo [*] Cleaning previous build...
if exist build rmdir /s /q build
if exist dist  rmdir /s /q dist

echo.
echo [*] Building (this can take 5-15 minutes the first time)...
python -m PyInstaller --clean --noconfirm kokoro_tts.spec
if errorlevel 1 (
    echo [!] Build failed.
    exit /b 1
)

echo.
echo [✓] Build complete.
echo     Run:  dist\KokoroTTS\KokoroTTS.exe
endlocal

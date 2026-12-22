@echo off
rem 第六期：Windows 构建脚本（onedir，产物 dist\deepsky-studio\deepsky.exe）
rem 用法：在仓库根目录双击，或在 cmd 中执行 packaging\build_windows.bat
setlocal
cd /d "%~dp0.."

if not exist .venv-build (
    python -m venv .venv-build || goto :error
)
call .venv-build\Scripts\activate.bat || goto :error

python -m pip install -U pip || goto :error
python -m pip install -e ".[imaging,gui]" pyinstaller || goto :error

pyinstaller --noconfirm --clean packaging\deepsky_studio.spec || goto :error

echo.
echo 构建完成：dist\deepsky-studio\deepsky.exe
echo 整目录拷贝即可离线运行（含 resources\）。
exit /b 0

:error
echo 构建失败，请检查上面的报错。
exit /b 1

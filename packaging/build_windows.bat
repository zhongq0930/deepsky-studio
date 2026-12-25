@echo off
rem Windows 构建脚本（onedir，唯一入口 dist\deepsky-studio\deepsky.exe）
rem 0.6.1：只打包命令行入口；不安装/不打包 PySide6，发布物里没有 deepsky-gui.exe
rem 0.5.2：必须 64 位 Python（4K 帧批量入库需要 >2GB 地址空间）
rem 用法：在仓库根目录双击，或在 cmd 中执行 packaging\build_windows.bat
setlocal
cd /d "%~dp0.."

python -c "import sys; sys.exit(0 if sys.maxsize > 2**32 else 1)" || (
    echo 构建失败：当前 python 是 32 位，请安装 64 位 Python 后重试。
    echo 检查命令：python -c "import sys; print(sys.maxsize)"
    exit /b 1
)

if not exist .venv-build (
    python -m venv .venv-build || goto :error
)
call .venv-build\Scripts\activate.bat || goto :error

python -c "import sys; sys.exit(0 if sys.maxsize > 2**32 else 1)" || (
    echo 构建失败：虚拟环境 .venv-build 是 32 位，删除后重装 64 位 Python 再运行。
    exit /b 1
)

python -m pip install -U pip || goto :error
rem 只装核心 + 成像 + 站点所需依赖；GUI 源码遗留，不进构建环境
python -m pip install -e ".[imaging]" pyinstaller || goto :error

pyinstaller --noconfirm --clean packaging\deepsky_studio.spec || goto :error

if exist dist\deepsky-studio\deepsky-gui.exe (
    echo 构建失败：产物里出现了 deepsky-gui.exe，请检查 spec 是否重新打包了 GUI。
    exit /b 1
)

echo.
echo 构建完成：dist\deepsky-studio\deepsky.exe
echo 整目录拷贝即可离线运行（含 resources\ 与 site\）。
exit /b 0

:error
echo 构建失败，请检查上面的报错。
exit /b 1

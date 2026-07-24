@echo off
:: PDF Editor 一键启动 (Windows)
:: 自动查找可用的 Python 环境运行

set "PROJECT_DIR=%~dp0"
set "PYTHON="

:: 优先使用 pdf_editor 环境
if exist "D:\Anaconda\envs\pdf_editor\python.exe" (
    set "PYTHON=D:\Anaconda\envs\pdf_editor\python.exe"
    echo [启动] 使用 pdf_editor 环境
) else if exist "D:\Anaconda\envs\hermes\python.exe" (
    set "PYTHON=D:\Anaconda\envs\hermes\python.exe"
    echo [启动] 使用 hermes 环境
) else (
    :: 回退到系统 Python
    where python >nul 2>&1
    if %errorlevel% equ 0 (
        set "PYTHON=python"
    ) else (
        echo [错误] 未找到 Python，请安装 Python 3.8+
        pause
        exit /b 1
    )
)

"%PYTHON%" "%PROJECT_DIR%run_gui.py" %*
pause

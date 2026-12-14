@echo off
title 志愿突击 · VolunteerSniper 控制台
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo ============================================================
echo   志愿突击 · VolunteerSniper 控制台 正在启动...
echo   首次运行会自动安装依赖（约 1~3 分钟），请耐心等待。
echo   启动后会自动弹出控制面板窗口；关闭本窗口即停止服务。
echo ============================================================

rem 优先使用项目内虚拟环境的 Python
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -u gui\launcher.py %*
  goto :done
)

rem 没有虚拟环境：找系统里的 Python
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)

rem 完全找不到 Python：尝试用 winget 自动装一个（Win10 1809+ / Win11 自带 winget）
if not defined PY (
  echo.
  echo [提示] 没有检测到 Python，正在尝试用 winget 自动安装 Python 3.12...
  winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
  where python >nul 2>nul && set "PY=python"
  if not defined PY (
    where py >nul 2>nul && set "PY=py -3"
  )
)

if not defined PY (
  echo.
  echo ============================================================
  echo  [启动失败] 没有找到 Python。
  echo  请打开 https://www.python.org/downloads/ 下载安装 Python 3.10+
  echo  安装时务必勾选 "Add python.exe to PATH"，装好后重新双击本文件。
  echo ============================================================
  pause
  exit /b 1
)

%PY% -u gui\launcher.py %*

:done
if errorlevel 1 (
  echo.
  echo 启动失败：请查看上面的提示。常见原因：网络无法下载依赖 / Python 版本太低。
  pause
)

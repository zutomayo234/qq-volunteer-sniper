@echo off
title 志愿突击 · 放行防火墙端口
cd /d "%~dp0"

rem 需要管理员权限：没有就自我提权
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo 正在请求管理员权限（请在弹出的窗口点「是」）...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

set "PORT=8788"
if not "%~1"=="" set "PORT=%~1"

netsh advfirewall firewall delete rule name="VolunteerSniper Panel" >nul 2>&1
netsh advfirewall firewall add rule name="VolunteerSniper Panel" dir=in action=allow protocol=TCP localport=%PORT% profile=any >nul
if %errorlevel%==0 (
  echo.
  echo OK - 已放行 TCP %PORT% 端口。
  echo   同一局域网的其他电脑 / 手机现在可以访问本机面板了：
  echo   地址见面板「设置 → 手机访问」（形如 http://本机IP:%PORT%/?token=令牌）
) else (
  echo.
  echo [失败] 添加防火墙规则失败，请确认是以管理员身份运行。
)
echo.
pause

@echo off
rem Double-click to set up the extra sign-in layers for /admin.
cd /d "%~dp0.."
python scripts\setup_login_security.py
echo.
pause

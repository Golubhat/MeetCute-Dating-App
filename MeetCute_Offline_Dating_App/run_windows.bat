@echo off

cd /d "%~dp0"
@REM If internet connection isn't there, assign "127.0.0.0" to URL
@REM If internet connection is there, assign the IPv4 Address to URL
set "address=http://192.168.0.137:8000"
where py >nul 2>nul

if %errorlevel%==0 (
    start "MeetCute Runtime" cmd /k py -3 server.py
) else (
    start "MeetCute Runtime" cmd /k python server.py
)

timeout /t 2 /nobreak >nul
start "MeetCute Runtime" "%address%"
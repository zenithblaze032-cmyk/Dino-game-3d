@echo off
REM ============================================================================
REM  Chrome Dino 3D - One-click launcher for Blender 4.5+
REM  Double-click this file to play immediately.
REM  Controls: SPACE/W/UP = jump | DOWN/S = duck | TAB = autopilot | F11 = fullscreen | ESC = quit to Blender
REM ============================================================================
setlocal
set "HERE=%~dp0"
set "BLEND=%HERE%DinoRunner3D.blend"
set "SCRIPT=%HERE%dino_game.py"

set "BLENDER=D:\Apps\Blender\blender.exe"
if not exist "%BLENDER%" (
    where blender.exe >nul 2>nul
    if not errorlevel 1 (
        for /f "delims=" %%i in ('where blender.exe') do (
            set "BLENDER=%%i"
            goto :found
        )
    )
    if exist "C:\Program Files\Blender Foundation\Blender 4.5\blender.exe" set "BLENDER=C:\Program Files\Blender Foundation\Blender 4.5\blender.exe"
)

:found
if not exist "%BLENDER%" (
    echo.
    echo  [Dino 3D] Blender was not found at D:\Apps\Blender\blender.exe
    echo  Edit this .bat file and set BLENDER to your blender.exe path.
    echo.
    pause
    exit /b 1
)
if not exist "%BLEND%" (
    echo.
    echo  [Dino 3D] Missing scene file: "%BLEND%"
    echo  Keep Play_Dino_3D.bat next to DinoRunner3D.blend.
    echo.
    pause
    exit /b 1
)

echo.
echo  Starting Chrome Dino 3D in FULLSCREEN (F11 toggles fullscreen, ESC returns to Blender)...
echo  Jump: SPACE / W / UP   Duck: DOWN / S   Camera: C   Day/Night: N
echo  Autopilot: TAB         Pause: P         Restart: R  Fullscreen: F11  Quit: ESC
echo.

"%BLENDER%" -M --enable-autoexec "%BLEND%" --python "%SCRIPT%" -- --dino-autostart

if errorlevel 1 (
    echo.
    echo  [Dino 3D] Blender exited with an error (code %errorlevel%).
    pause
)
endlocal

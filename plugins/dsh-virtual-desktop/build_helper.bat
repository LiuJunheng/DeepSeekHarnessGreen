@echo off
rem Build the virtual desktop helper wrapper with the built-in .NET Framework C# compiler.
rem No .NET SDK or extra runtime is required.
setlocal
set "SCRIPT_DIR=%~dp0"
set "COMPILER=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%COMPILER%" set "COMPILER=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%COMPILER%" (
    echo [ERROR] csc.exe not found. .NET Framework 4 is required.
    exit /b 1
)
if not exist "%SCRIPT_DIR%bin" mkdir "%SCRIPT_DIR%bin"
"%COMPILER%" -nologo -platform:x64 -optimize+ -codepage:65001 -r:System.Drawing.dll -r:System.Windows.Forms.dll -out:"%SCRIPT_DIR%bin\VdHelperWrapper.exe" "%SCRIPT_DIR%src\VdHelperWrapper.cs"
if errorlevel 1 (
    echo [ERROR] Build failed.
    exit /b 1
)
echo [OK] Built %SCRIPT_DIR%bin\VdHelperWrapper.exe
exit /b 0

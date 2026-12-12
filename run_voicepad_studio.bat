@echo off
setlocal
call "%~dp0run_codex_dictation.bat" --studio %*
exit /b %ERRORLEVEL%

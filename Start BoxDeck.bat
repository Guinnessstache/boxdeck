@echo off
title BoxDeck
cd /d "%~dp0"
where py >nul 2>nul && (py -3 boxdeck.py %* & goto done)
where python >nul 2>nul && (python boxdeck.py %* & goto done)
echo Python 3 was not found. Install it with:
echo     winget install Python.Python.3.13
echo then run this file again.
:done
pause

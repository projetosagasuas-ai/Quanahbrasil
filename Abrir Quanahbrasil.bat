@echo off
title Quanahbrasil
cd /d "%~dp0"
python server.py
if errorlevel 1 (
  echo.
  echo Nao consegui iniciar. Confira se o Python esta instalado.
  pause
)

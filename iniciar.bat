@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul
title ONU Pilot IXC - Central de Autorizacao FTTH (Supervisor Ativo)
cd /d "%~dp0"

set "PY_BIN="
if exist "venv\Scripts\python.exe" set "PY_BIN=venv\Scripts\python.exe"
if "!PY_BIN!"=="" if exist ".venv\Scripts\python.exe" set "PY_BIN=.venv\Scripts\python.exe"

if "!PY_BIN!"=="" (
    echo [1/3] Criando ambiente virtual...
    py -3 -m venv venv || python -m venv venv
    set "PY_BIN=venv\Scripts\python.exe"
)

echo [2/3] Verificando dependencias...
"!PY_BIN!" -m pip install -q -r requirements.txt

if not exist ".env" (
    copy .env.example .env >nul
    echo Arquivo .env criado. Preencha TELEGRAM_BOT_TOKEN, IXC_URL, IXC_TOKEN e DASHBOARD_PASSWORD e rode novamente.
    notepad .env
    pause
    exit /b
)

echo [3/3] Iniciando Supervisor desacoplado + Bot + Painel Web...
echo       ^(Os botoes Reiniciar e Upgrade reiniciam apenas o Worker, mantendo esta janela aberta^)
set "OPEN_BROWSER=1"

:supervisor_loop
"!PY_BIN!" run_supervisor.py
set "SUP_EXIT=!errorlevel!"
set "OPEN_BROWSER=0"

if "!SUP_EXIT!"=="0" (
    echo.
    echo [SUPERVISOR] Encerrado normalmente ^(codigo 0^).
    pause
    exit /b 0
)

echo.
echo [AVISO] Supervisor encerrou com codigo !SUP_EXIT!. Religando em 3 segundos... ^(Pressione Ctrl+C para sair^)
timeout /t 3 /nobreak >nul
goto supervisor_loop

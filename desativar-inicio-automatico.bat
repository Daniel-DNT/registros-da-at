@echo off
cd /d "%~dp0"
if not exist venv\Scripts\python.exe goto sem_instalacao
venv\Scripts\python.exe inicio_automatico.py desativar
if errorlevel 1 pause
exit /b

:sem_instalacao
echo Rode primeiro o arquivo instalar.bat
pause

@echo off
cd /d "%~dp0"
set PY=py -3
%PY% --version >nul 2>&1
if errorlevel 1 set PY=python
%PY% --version >nul 2>&1
if errorlevel 1 goto sem_python

echo Instalando. Pode demorar alguns minutos...
%PY% -m venv venv
if errorlevel 1 goto erro
venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto erro
echo.
echo Instalacao concluida. Agora abra o arquivo iniciar.bat
echo Para ligar sozinho junto com o Windows: ativar-inicio-automatico.bat
pause
exit /b 0

:sem_python
echo Python nao encontrado. Instale o Python marcando a opcao "Add Python to PATH".
pause
exit /b 1

:erro
echo.
echo A instalacao falhou. Confira se este computador esta com internet.
pause
exit /b 1

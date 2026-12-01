@echo off
cd /d "%~dp0"
echo == Criando ambiente Python ==
if not exist .venv py -3 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
echo == Instalando dependencias (Whisper, Piper, CUDA) ==
.venv\Scripts\python -m pip install -r requirements.txt
echo == Baixando voz ==
.venv\Scripts\python baixar_voz.py
echo == Liberando a porta 8765 no firewall (redes privadas) ==
powershell -Command "Start-Process netsh -Verb RunAs -ArgumentList 'advfirewall firewall add rule name=\"James cerebro\" dir=in action=allow protocol=TCP localport=8765 profile=private'"
echo.
echo Pronto. Rode iniciar_cerebro.bat
pause

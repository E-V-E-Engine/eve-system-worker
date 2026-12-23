@echo off
cd /d "%~dp0"
docker compose --env-file backend/.env -f docker-compose.worker.yml up --build -d --wait doc-worker
if errorlevel 1 exit /b 1
echo Documentation worker registered on port 5002.
if defined EVE_FRONTEND_URL start "" "%EVE_FRONTEND_URL%"

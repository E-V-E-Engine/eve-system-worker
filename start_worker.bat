@echo off
cd /d "%~dp0"

echo Starting EVE Worker...
docker compose -f docker-compose.worker.yml up -d

timeout /t 5 > nul

echo Opening EVE Interface...
start http://parvathy.local
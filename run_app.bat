@echo off
cd /d "%~dp0"
if not defined CLERK_PASSWORD set /p CLERK_PASSWORD=Clerk password (min 8 chars): 
if not defined AO_PASSWORD set /p AO_PASSWORD=AO password (min 8 chars): 
if not defined CASHBOOK_MODE set CASHBOOK_MODE=production
if not defined ADMIN_PASSWORD set /p ADMIN_PASSWORD=Admin password (min 8 chars): 
python -m streamlit run app.py --server.address localhost
pause

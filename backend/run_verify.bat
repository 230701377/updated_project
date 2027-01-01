@echo off
cd /d "E:\Application\CLM-1\backend"
call .\.venv\Scripts\activate.bat
python verify_routes.py

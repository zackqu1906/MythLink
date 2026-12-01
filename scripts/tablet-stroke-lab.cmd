@echo off
cd /d "%~dp0.."
if exist ".runtime\venv\Scripts\python.exe" (
  ".runtime\venv\Scripts\python.exe" -m tools.tablet_stroke_lab.server
) else (
  python -m tools.tablet_stroke_lab.server
)
pause

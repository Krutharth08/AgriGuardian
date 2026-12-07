@echo off
rem Registers a Windows scheduled task that runs Learn_From_Feedback.bat every Sunday at 02:00 (laptop must be on).
rem Remove it again with:  schtasks /Delete /TN "AgriGuardian Weekly Learning" /F
cd /d "%~dp0"
schtasks /Create /TN "AgriGuardian Weekly Learning" /SC WEEKLY /D SUN /ST 02:00 /TR "\"%~dp0Learn_From_Feedback.bat\"" /F
pause

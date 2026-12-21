@echo off
powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -Command "& ([ScriptBlock]::Create([IO.File]::ReadAllText('C:\ProbeInput\smoke.ps1')))"

' Hidden launcher for QianchuanOps-KeepAlive.
' wscript.exe is a GUI-subsystem host (no console window). It starts the
' keep-alive script with window style 0, so the PowerShell console does not
' flash on screen every minute while the guard keeps running.
Option Explicit
Dim fso, shell, base, script, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
script = base & "\keep-alive.ps1"
cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & script & """ -BackendPort 8000 -FrontendPort 5173"
shell.Run cmd, 0, True

Option Explicit

Dim shell, fso, scriptFolder, onlyTools, launcher

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptFolder = fso.GetParentFolderName(WScript.ScriptFullName)
onlyTools = fso.GetParentFolderName(scriptFolder)
launcher = onlyTools & "\启动OnlyTools.vbs"
If fso.FileExists(launcher) Then shell.Run "wscript.exe """ & launcher & """", 0, False

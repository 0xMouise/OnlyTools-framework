Set shell = CreateObject("WScript.Shell")
project = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
onlytools = CreateObject("Scripting.FileSystemObject").GetParentFolderName(project)
pythonw = onlytools & "\python3\pythonw.exe"
shell.Run """" & pythonw & """ """ & project & "\app.py""", 0, False

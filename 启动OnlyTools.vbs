Option Explicit

Dim shell, fso, scriptFolder, onlyTools, searchTools, pythonw, python, service, processes, process, commandLine
Dim foxRunning, onefoxRunning

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptFolder = fso.GetParentFolderName(WScript.ScriptFullName)
If fso.FileExists(scriptFolder & "\FoxTools\app.py") Then
    onlyTools = scriptFolder
    searchTools = scriptFolder & "\FoxTools"
Else
    searchTools = scriptFolder
    onlyTools = fso.GetParentFolderName(searchTools)
End If
pythonw = onlyTools & "\python3\pythonw.exe"
python = onlyTools & "\python3\python.exe"
foxRunning = False
onefoxRunning = False

On Error Resume Next
Set service = GetObject("winmgmts:\\.\root\cimv2")
Set processes = service.ExecQuery("SELECT Name, CommandLine FROM Win32_Process WHERE Name='pythonw.exe' OR Name='python.exe'")
For Each process In processes
    commandLine = LCase("" & process.CommandLine)
    If InStr(commandLine, LCase(searchTools & "\app.py")) > 0 Then foxRunning = True
    If InStr(commandLine, LCase(onlyTools & "\loader.py")) > 0 Or InStr(commandLine, LCase(onlyTools & "\main.py")) > 0 Then onefoxRunning = True
Next
On Error GoTo 0

If Not onefoxRunning Then
    shell.CurrentDirectory = onlyTools
    shell.Run """" & python & """ """ & onlyTools & "\loader.py""", 0, False
End If

If Not foxRunning Then
    shell.Run """" & pythonw & """ """ & searchTools & "\app.py""", 0, False
End If

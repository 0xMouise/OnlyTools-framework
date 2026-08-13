Option Explicit

Dim shell, fso, scriptFolder, onlyTools, searchTools, pythonw, python, service, processes, process, commandLine
Dim searchRunning, onlyToolsRunning, startInTray, argument

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptFolder = fso.GetParentFolderName(WScript.ScriptFullName)
If fso.FileExists(scriptFolder & "\OnlySearch\app.py") Then
    onlyTools = scriptFolder
    searchTools = scriptFolder & "\OnlySearch"
ElseIf fso.FileExists(scriptFolder & "\FoxTools\app.py") Then
    onlyTools = scriptFolder
    searchTools = scriptFolder & "\FoxTools"
Else
    searchTools = scriptFolder
    onlyTools = fso.GetParentFolderName(searchTools)
End If
pythonw = onlyTools & "\python3\pythonw.exe"
python = onlyTools & "\python3\python.exe"
searchRunning = False
onlyToolsRunning = False
startInTray = False
For Each argument In WScript.Arguments
    If LCase(CStr(argument)) = "--start-in-tray" Then startInTray = True
Next

On Error Resume Next
Set service = GetObject("winmgmts:\\.\root\cimv2")
Set processes = service.ExecQuery("SELECT Name, CommandLine FROM Win32_Process WHERE Name='pythonw.exe' OR Name='python.exe'")
For Each process In processes
    commandLine = LCase("" & process.CommandLine)
    If InStr(commandLine, LCase(searchTools & "\app.py")) > 0 Then searchRunning = True
    If InStr(commandLine, LCase(onlyTools & "\loader.py")) > 0 Or InStr(commandLine, LCase(onlyTools & "\main.py")) > 0 Then onlyToolsRunning = True
Next
On Error GoTo 0

If Not onlyToolsRunning Then
    shell.CurrentDirectory = onlyTools
    If startInTray Then
        shell.Run """" & python & """ """ & onlyTools & "\loader.py"" --start-in-tray", 0, False
    Else
        shell.Run """" & python & """ """ & onlyTools & "\loader.py""", 0, False
    End If
End If

If Not searchRunning Then
    shell.Run """" & pythonw & """ """ & searchTools & "\app.py""", 0, False
End If

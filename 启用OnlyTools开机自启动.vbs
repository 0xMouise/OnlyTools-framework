Option Explicit

Dim shell, fso, root, startup, link, shortcut, launcher
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
launcher = root & "\FoxTools\启动OnlyTools+OnlySearch.vbs"
startup = shell.SpecialFolders("Startup")
link = startup & "\OnlyTools.lnk"

Set shortcut = shell.CreateShortcut(link)
shortcut.TargetPath = shell.ExpandEnvironmentStrings("%SystemRoot%\System32\wscript.exe")
shortcut.Arguments = """" & launcher & """"
shortcut.WorkingDirectory = root
shortcut.WindowStyle = 7
If fso.FileExists(root & "\config\onlytools-avatar.ico") Then
    shortcut.IconLocation = root & "\config\onlytools-avatar.ico,0"
End If
shortcut.Description = "OnlyTools 与 OnlySearch 开机启动"
shortcut.Save
MsgBox "OnlyTools 开机自启动已启用。", 64, "OnlyTools"

Option Explicit

Dim shell, fso, link
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
link = shell.SpecialFolders("Startup") & "\OnlyTools.lnk"
If fso.FileExists(link) Then
    fso.DeleteFile link, True
    MsgBox "OnlyTools 开机自启动已关闭。", 64, "OnlyTools"
Else
    MsgBox "当前没有发现 OnlyTools 开机自启动项。", 48, "OnlyTools"
End If

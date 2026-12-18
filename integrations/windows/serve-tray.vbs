Option Explicit
Dim shell, fso, scriptDir, ps1, cmd, i, arg, rc
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
ps1 = scriptDir & "\serve-tray.ps1"
cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & ps1 & """"
For i = 0 To WScript.Arguments.Count - 1
  arg = WScript.Arguments(i)
  If InStr(arg, " ") > 0 Then
    arg = """" & arg & """"
  End If
  cmd = cmd & " " & arg
Next
rc = shell.Run(cmd, 0, True)
WScript.Quit rc

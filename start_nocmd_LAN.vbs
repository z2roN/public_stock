Dim sh, fso, dir, ok
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
ok = False
On Error Resume Next
Err.Clear
sh.Run "pyw -3 """ & dir & "\app.py"" --host 0.0.0.0", 0, False
If Err.Number = 0 Then ok = True
If Not ok Then
  Err.Clear
  sh.Run "pythonw """ & dir & "\app.py"" --host 0.0.0.0", 0, False
  If Err.Number = 0 Then ok = True
End If
On Error GoTo 0
If Not ok Then
  MsgBox "Python is not installed." & vbCrLf & "Install Python 3.9 or later from https://www.python.org/downloads/" & vbCrLf & "(check Add python.exe to PATH), then run this again.", 16, "Stock Manager"
End If

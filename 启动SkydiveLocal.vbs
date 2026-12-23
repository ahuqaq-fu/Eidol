Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")
BaseDir = FSO.GetParentFolderName(WScript.ScriptFullName)
PythonW = BaseDir & "\.venv\Scripts\pythonw.exe"
WshShell.CurrentDirectory = BaseDir
WshShell.Run """" & PythonW & """ -m skydive.app", 0, False

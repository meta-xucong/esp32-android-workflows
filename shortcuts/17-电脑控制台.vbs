Option Explicit
Dim shell, files, folder, batch, work, quote, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
batch = files.BuildPath(folder, files.GetBaseName(WScript.ScriptFullName) & ".cmd")
work = files.BuildPath(files.GetParentFolderName(folder), ".local")
If Not files.FolderExists(work) Then files.CreateFolder work
shell.Environment("Process").Item("PHONEFLOW_NO_WAIT") = "1"
quote = Chr(34)
command = quote & shell.ExpandEnvironmentStrings("%ComSpec%") & quote & " /d /s /c " _
    & quote & quote & batch & quote & " >> " & quote & files.BuildPath(work, "console-launch.log") & quote _
    & " 2>&1" & quote
shell.Run command, 0, False

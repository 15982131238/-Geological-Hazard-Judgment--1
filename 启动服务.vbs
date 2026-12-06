' 启动服务.vbs — 后台静默启动地质灾害识别服务（无窗口）
' 开机自启用：把本文件放到 Windows 启动文件夹即可

Set objShell = CreateObject("WScript.Shell")
' 获取脚本所在目录
strDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
' 后台静默运行 run_server.py（0 = 隐藏窗口，False = 不等待）
objShell.Run "cmd /c cd /d """ & strDir & """ && python 13_backend\run_server.py", 0, False

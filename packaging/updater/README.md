# 循图离线更新包

1. 在旧版保存正在编辑的区域，退出循图。
2. 把更新 ZIP 解压到原 `RouteOverlay.exe` 所在目录。解压后，`RouteOverlay-Updater` 文件夹应和旧版 `RouteOverlay.exe` 并排。
3. 双击 `RouteOverlay-Updater` 里的 `RouteOverlay-Updater.exe`。看到「升级完成」后，从原位置打开 `RouteOverlay.exe`。

更新程序会替换程序文件、运行库和随附说明，并补齐新增样例。`settings.json`、个人 `.routepack` 和已有样例都会保留。旧版程序文件备份在 `RouteOverlay-Backup-v…` 文件夹，可在确认新版正常后清理。

升级需要目录可写，并有空间解包新版程序。更新包中的 `payload.zip`、`payload.txt` 和更新程序请放在一起。

如果升级中断，请用同版本或更新版本的离线更新包对原目录重新运行升级器。它会先读取上次的更新记录，完成恢复后再继续安装。失败详情可查看原程序目录下的 `logs/update.log`。

供命令行调用时，在循图退出后执行 `RouteOverlay-Updater.exe --install-dir <循图目录>`。退出码 0 表示升级成功或已是目标版本，其他退出码表示失败。

# 循图 · 原神路线叠加工具

循图把手绘路线和从攻略图提取的路线叠加到原神小地图上。用自己的游戏截图建立区域，可保存为 `.routepack`，下次打开继续使用。程序通过系统截图在本机定位，不读写游戏内存、不注入游戏进程。

适用于 **Windows 10 2004 及以上或 Windows 11（x64）**。游戏需使用窗口化或无边框窗口，小地图固定朝北。长时间跑图与失效恢复仍待完整实测。

## 快速开始

已发布的便携 ZIP 可在 [GitHub Releases](https://github.com/HustThulium/mihoyo_xuntu/releases) 下载。完整解压到可写目录，双击 `RouteOverlay.exe` 即可运行，无需安装 Python。区域组和新版导入清理从 `v0.2.0` 起提供。

1. 选择游戏窗口，关闭游戏大地图，在「小地图位置设置…」中框选小地图。
2. 打开随包的样例 `.routepack`，或从游戏大地图「新建区域」，手绘路线或导入攻略图。
3. 关闭游戏大地图，点击「开始叠加」，回到游戏的对应区域。按 **Ctrl+Alt+F9** 可开始或停止叠加，**Ctrl+Alt+F11** 可切换截图模式。

随包样例的使用步骤见 [发布包说明](packaging/README.md)。

## 升级便携版

从 v0.2.0 起，可以在「设置 → 关于」检查更新。启动时发现可安装的正式版也会提示。选择「下载并安装」后，循图会校验更新包，安装并重启。下载失败时，可在 [GitHub 发布页](https://github.com/HustThulium/mihoyo_xuntu/releases)手动下载。

从 v0.1.0 升级时，先退出循图，再把离线更新包解压到旧版 EXE 所在目录，运行 `RouteOverlay-Updater` 文件夹中的 `RouteOverlay-Updater.exe`。升级器会保留设置、个人路线和已有样例，并备份旧版程序文件。

## 多区域叠加

把多份 `.routepack` 放在同一个文件夹，切换到「区域组模式」，点「打开区域组」选择该文件夹，再开始叠加。循图根据当前小地图自动切换路线，重叠区域同时匹配成功时可以一起显示。

## 导入路线图

1. 在地图上方的绘制工具栏点击「导入路线图…」，选择整图或框选路线和周围地形。透明 PNG 的边缘和孔洞会保留。只有线条、看不到地形的图片可能无法自动匹配。
2. 核对匹配位置后，切换到「只看本次墨迹」，调节灵敏度，检查细线和点位是否完整。切回「叠加底图」可对照已有路线。
3. 可多次点击「自动清理」，每轮都根据剩余墨迹清理碎块。也可先用橡皮擦断开与路线相连的杂块，再清理。按 **Ctrl+Z** 可逐步撤销。
4. 点击「保存墨迹」合入当前编辑的区域，再按 **Ctrl+S** 写入文件。

## 从源码运行与构建

使用 Python 3.12 x64。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe run.py
```

如果沿用安装过 `opencv-python` 的旧虚拟环境，请先卸载它，再按锁定文件安装依赖。两种 OpenCV wheel 共用 `cv2` 模块。

- 运行测试 `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`。
- 在 Windows 桌面会话运行 `.\release.cmd`，在 `dist/release/` 生成完整运行 ZIP、离线更新 ZIP、各自的 `.sha256` 校验文件和 Qt 源码 ZIP。

依赖与许可见 [第三方声明](THIRD_PARTY_NOTICES.md)。

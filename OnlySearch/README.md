# OnlySearch

OnlySearch 是 OnlyTools 的键盘优先快速搜索组件。它直接读取 OnlyTools 的 `config/tools.json`，通过全局快捷键弹出搜索框并启动已有工具。

详细文档：[别名与参数模板使用说明](使用说明-别名与参数模板.md)

应用与系统托盘使用 `assets\foxtools.png` 中的狐狸扳手图标。

## 使用

1. 双击 `启动OnlySearch.vbs`。
2. 默认按 `Alt + Space` 呼出搜索框。
3. 输入工具名称、分类、标签或路径。
4. 使用方向键选择，按 Enter 启动，按 Esc 隐藏。
5. 工具结果支持与 OnlyTools 主界面一致的右键菜单。

OnlySearch 放在 `OnlyTools\OnlySearch` 中，会根据自身位置自动找到 OnlyTools，不依赖盘符。整个 OnlyTools
文件夹移动到其他磁盘或电脑后仍可直接运行。

托盘菜单的“主题”中可以选择跟随系统、黑夜或白天模式。

OnlySearch 会实时监控 `config\tools.json`。通过 OnlyTools 新增、删除或修改工具后，搜索索引会在短暂防抖后自动同步，无需重启或手动刷新。

## 高效操作

- 支持中文、拼音全拼和拼音首字母搜索，例如 `bingxie`、`bx`。
- 可在 `data\aliases.json` 中为工具维护中文用途别名。
- OnlySearch 会根据启动次数与最近使用时间优化搜索排序。
- `Enter` 普通启动，`Ctrl + Enter` 以管理员权限启动。
- 工具名称后直接输入本次参数，例如 `fscan -h 10.0.0.0/24`。临时参数会覆盖本次默认参数，但不会修改 OnlyTools 配置。
- 位置参数可以使用分隔符，例如 `tool :: target.txt`。
- 在结果上按 `Ctrl+D` 可以收藏或取消收藏。
- 输入 `>` 可以浏览命令；`>recent` 查看最近启动，`>favorites` 查看收藏。
- 支持 `>reload`、`>settings`、`>logs` 和 `>theme dark|light|system`。
- 支持 `>aliases` 打开可视化别名管理。
- 缺失的本地工具只会在搜索结果中显示 `⚠`，不会污染默认界面。
- 运行与错误日志保存在 `logs\foxtools.log`，自动轮转并最多保留三份历史。
- 选中工具后按 `Ctrl+Alt+1～9` 绑定快捷槽位，按 `Alt+1～9` 启动对应工具。
- 设置中可选择 CMD、PowerShell 或 Windows Terminal 作为命令行工具终端。
- 参数模板可从托盘“参数模板”或 `>parameters` 管理。
- 使用 `工具名 @模板名` 启动模板，例如 `fscan @内网扫描`。
- 每个工具自动保留最近 20 条去重的临时参数历史。
- 普通启动的进程如果在 1.5 秒内以非零代码退出，会通过托盘提示。
- 配置变化会自动生成滚动备份；`>backup` 立即备份，`>backups` 打开目录，`>restore` 恢复最近备份。
- 搜索采用强匹配优先；名称或别名已经命中时，不再混入描述中的弱模糊结果。
- 选中工具后按 `Tab` 补全完整名称，并展开默认参数、命名模板和最近参数命令。
- 补全后的命令建议可用方向键选择并按 Enter 启动。

## 开机启动

右键 `安装开机启动.ps1`，选择“使用 PowerShell 运行”。如需取消，运行 `移除开机启动.ps1`。

## 调试

双击 `启动OnlySearch-调试.bat` 可显示错误信息。

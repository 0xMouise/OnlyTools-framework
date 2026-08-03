# OnlyTools Framework

OnlyTools 是面向 Windows 的智能安全工具管理与快速启动框架，包含主界面、OnlySearch 快捷搜索、健康检查、AI 便携包导入和本地 MCP 桥接。

本仓库是**框架源码版**，不包含第三方安全工具、内置 Python/Java/MCP 运行时、个人工具目录、日志或运行状态。完整功能说明见 [README-OnlyTools.md](README-OnlyTools.md)。

## 本地准备

1. 安装 Python 3.11 或兼容版本。
2. 执行 `python -m pip install -r requirements.txt`。
3. 在项目根目录创建 `tools`，并通过界面添加自己有权使用的工具。
4. 执行 `python main.py`。

仓库内的 VBS/BAT 便携启动脚本默认寻找项目内的 `python3` 运行时；源码方式使用时请直接执行系统 Python，或自行放置便携运行时。MCP 默认没有批准任何目录项，也默认禁止执行，需由使用者自行配置白名单。

## 许可

项目源码按 [GNU GPL v3](LICENSE) 发布。第三方工具各自适用其原始许可证，本仓库不分发这些工具。


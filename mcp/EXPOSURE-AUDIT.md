# OnlyTools MCP 暴露审计

审计日期：2026-08-01

## 结论

OnlyTools 当前有 230 条注册记录。资料白名单有 26 条，其余 204 条默认不可见；按用户的授权靶场需求，这 26 条命令行/Python入口现均可通过稳定 ID 和参数数组执行。4 个目标型适配器继续作为快捷入口。

## 快捷执行适配器（4）

- Httpx辅助工具：单个 HTTP(S) URL。
- Ehole指纹识别工具魔改版：单个 HTTP(S) URL。
- P1finger指纹识别：单个 HTTP(S) URL。
- subfinder：单个完整域名。

完整注册执行层还覆盖 Nuclei、Fscan、FFUF、gobuster、Afrog 等白名单入口，由 Agent 传入各工具自己的参数数组。TideFinger 版本过期、Web-SurvivalScan 具有交互和写状态副作用，这些事实会继续显示在审计说明中，但靶场模式不再人为阻止 Agent 选择它们。

## 当前白名单

### 被动信息收集（3）

- OneForALL
- ENScan
- subfinder

### 主动识别与枚举（14）

- APP信息收集工具探测工具
- DirSearch目录探测工具
- Ehole指纹识别工具魔改版
- FFUF
- Fscan_V2.0
- gobuster
- Httpx辅助工具
- Kscan-1.85稳定版
- P1finger指纹识别
- TideFinger指纹识别工具
- URLFinder
- VEO指纹识别工具
- Web-SurvivalScan
- WebPack信息探测工具

### 漏洞检测（8）

- Afrog可定制化漏洞扫描工具
- DDDD漏扫工具
- Libra
- Nuclei
- Rscan
- Serein
- Xscan
- yinvulkiller

### 本地辅助（1）

- 杂项加密解密小工具(MD5版)

## 仍然排除

- Mimikatz 等凭据获取和后渗透工具。
- GoExec、Neo-reGeorg、Frp 等远程执行、代理或隧道工具。
- HeavenlyBypassAV、GBitsTools 等免杀或绕过工具。
- SQLMap、Fastjson利用、ThinkPHP利用等直接利用类工具。
- xlsx_tool、xxe_tool 等恶意文件生成工具。
- GUI、网页、Java 图形程序和用途含混、类型错配的交互程序。

## 强制边界

- 26 条目录记录同时构成注册执行入口集合；新增工具仍不会自动暴露。
- 有参数的记录只返回注册表已有的帮助预览；没有参数的记录标记为 `metadata_only`，不猜测命令。
- 网络目标相关记录标记 `target_authorization_required=true`。
- 白名单工具的稳定 ID、入口范围、入口存在性和类型会在每次请求时复核。
- 新增工具默认不可见；白名单记录被移动、改型或删除时服务失败关闭。
- MCP 不提供注册表外程序路径、CMD/PowerShell 字符串、install/save/delete 等方法；通用运行入口只接受稳定工具身份和参数数组。
- 真实运行要求总开关和执行开关同时开启，并要求调用方明确确认单一目标授权。
- 执行使用参数数组和 `shell=false`，有固定超时、速率、输出、并发锁和审计目录边界。
- 注册执行支持最长 1 小时的同步/后台任务，后台任务可按 `run_id` 查询或取消。

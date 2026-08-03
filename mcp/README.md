# OnlyTools MCP（靶场注册执行模式）

这个 MCP 让支持 MCP 的 Agent 查询 OnlyTools 注册表，并在授权靶场中执行 26 个已注册的命令行/Python 工具。Agent 可以传入完整参数数组；Httpx、EHole、P1finger、subfinder 还提供更方便的目标型快捷适配器。

OnlyTools 的“设置 → MCP”提供跨客户端总开关和独立的“受控执行”开关。总开关关闭后客户端仍可完成 MCP 握手，但所有调用返回 `mcp_disabled`；执行开关关闭后目录与计划预览仍可用，真实运行返回 `execution_disabled`。开关对已经连接的 Agent 下一次调用立即生效。

## 当前开放范围

- 只使用 `config/mcp_policy.json` 的静态白名单。
- 当前开放 26 个被动信息收集、主动识别/枚举、漏洞检测或本地辅助工具。
- 26 条白名单工具全部可通过注册入口执行；入口只能由工具名称或稳定 ID 选择。
- Httpx、EHole、P1finger、subfinder 另有 4 个固定参数快捷适配器。
- GUI、网页、交互式程序、凭据获取、后渗透、免杀、代理隧道、恶意文件生成、WebShell 管理和直接利用类默认排除。
- 新加入 OnlyTools 的工具不会自动进入 MCP，必须先审计并手动加入稳定工具 ID。

## 提供的能力

- `onlytools_catalog_summary`
- `onlytools_list_categories`
- `onlytools_list_tools`
- `onlytools_search_tools`
- `onlytools_get_tool`
- `onlytools_list_executable_tools`
- `onlytools_plan_execution`
- `onlytools_run_authorized_tool`
- `onlytools_list_registered_runnable_tools`
- `onlytools_plan_registered_tool`
- `onlytools_run_registered_tool`
- `onlytools_start_registered_tool`
- `onlytools_get_run`
- `onlytools_cancel_run`
- 资源 `onlytools://catalog/summary`

目录返回内容经过裁剪和脱敏；实际运行能力通过注册执行接口单独发现。MCP 不接受 `cmd /c ...`、PowerShell 文本或任意 EXE 路径，只能从 26 条稳定身份记录中选择入口。

每条工具还包含 `mcp_profile`、`mcp_profile_label`、`target_authorization_required` 和 `documentation_level`。列表与搜索可以用 `profile` 筛选：`passive_recon`、`active_recon`、`vulnerability_detection` 或 `local_utility`。

## 受控执行边界

- 每次只接受一个 HTTP(S) URL；subfinder 只接受一个完整域名。
- 调用方必须显式传入 `authorization_confirmed=true`，确认目标属于已授权范围。
- 参数由适配器固定生成，拒绝命令文本、Shell 元字符注入、凭据 URL 和多目标输入。
- 使用 `shell=false`，最长 180 秒、速率/并发上限 20、进程输出上限 5 MiB、返回内容最多 96 KiB。
- 同一时间只运行一个 MCP 任务；超时或输出超限会终止本次创建的进程树。
- 每次运行在 `config/mcp_runs/<run_id>` 写入请求、结果和有限输出，便于本机审计。

典型调用先预览、再执行：

```json
{
  "request": {
    "tool": "Httpx辅助工具",
    "target": "https://authorized.example",
    "timeout_seconds": 60,
    "rate_limit": 5
  }
}
```

确认预览后调用 `onlytools_run_authorized_tool`，在同一 `request` 中补充 `authorization_confirmed: true` 和可选的 `authorization_note`。这些字段只是强制确认和本地审计记录，调用者仍需自行保证测试授权真实有效。

## 26 工具靶场执行

先调用 `onlytools_list_registered_runnable_tools` 获取名称、稳定 ID、入口类型和已有帮助参数。然后使用 `onlytools_plan_registered_tool` 预览完整参数数组：

```json
{
  "request": {
    "tool": "Nuclei",
    "arguments": [
      "-u", "http://靶场地址",
      "-jsonl",
      "-o", "{run_dir}\\nuclei.jsonl"
    ],
    "timeout_seconds": 1800
  }
}
```

- 短任务可调用 `onlytools_run_registered_tool` 并直接等待 stdout/stderr。
- 长任务调用 `onlytools_start_registered_tool`，立即取得 `run_id`。
- 使用 `onlytools_get_run` 轮询后台状态并读取最终结果。
- 使用 `onlytools_cancel_run` 终止该 `run_id` 对应的后台进程树。
- `{run_dir}` 会替换为本次审计目录，适合传给工具的 `-o`、`--output` 等参数。
- 参数以字符串数组原样传递，不经过 CMD、PowerShell 或 Shell 解析；最长任务时间为 1 小时。

工具是否支持某个参数仍由工具自身决定。建议 Agent 先查询工具详情或以帮助参数生成一次计划，再组合侦察、枚举、指纹、目录发现和漏洞检测流程。

## 客户端配置

先运行 `install.ps1` 创建独立运行环境。Codex 可合并 `codex-config.example.toml`；使用 JSON 配置的客户端可合并 `client-config.example.json` 中的 `onlytools` 节点。保存后重启对应客户端。

MCP 客户端必须以数组方式传递 `args`。服务使用 stdout 传输协议，不会向 stdout 输出普通日志。

设置页还提供配置预览、一键复制和后台连接测试。总开关只控制 OnlyTools 是否允许访问，不会擅自修改 Codex、Claude Desktop 等外部客户端配置。

可用以下命令独立验证真实 stdio 握手：

```powershell
C:\path\to\OnlyTools\mcp_runtime\Scripts\python.exe C:\path\to\OnlyTools\mcp\smoke_test.py
```

开发验收还可执行 `mcp\execution_smoke_test.py`；它只启动临时的 `127.0.0.1` HTTP 服务，并让 Httpx 访问该本机回环地址，不连接外部目标。

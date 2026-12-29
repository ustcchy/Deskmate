# Trio 5.0.1 · Windows x64

## 打开应用

1. 使用 Windows 10 或 11 的 x64 电脑，准备 .NET Framework 4.8 与 Microsoft Edge WebView2 Evergreen 运行时。内置 Python，无需安装开发工具。
2. 核对 ZIP 的 SHA-256 与发布方提供的校验值一致。在下载目录用 PowerShell 运行以下命令。

    Get-FileHash .\Trio-Windows-x64.zip -Algorithm SHA256

3. 右键 ZIP 选「全部解压」，放进当前用户可写的本机目录。打开「Trio 5.0.1」中的 Trio.exe。请保留旁边的 DLL、app 和 python 文件夹。需要快捷方式时，右键 Trio.exe，选择「发送到 → 桌面快捷方式」。
4. Windows 包尚无发布者代码签名。遇到系统警告，先检查来源和摘要。无需管理员权限，不要关闭系统保护。

微软官方下载页
- WebView2　https://developer.microsoft.com/microsoft-edge/webview2/
- .NET Framework 4.8　https://dotnet.microsoft.com/download/dotnet-framework/net48

## 连接模型

打开左下角「设置 → 模型与连接」。只需准备一种服务。可用同一个账号承担四个角色，真实请求会消耗服务额度。

- Codex 使用支持 app-server 的 Windows 原生 codex.exe。可先点「检查连接」，找不到时点「选择 codex.exe」。请核对程序路径和来源，手选文件按 SHA-256 确认，升级后可能需重新选择。npm 安装时选择包内的 Windows 原生程序，不能选 codex.cmd、PowerShell 脚本或 WSL 命令。点「登录」后在浏览器完成授权，回到 Trio 再检查。Trio 使用独立的 Codex 登录目录。
- Gemini 需要兼容的 Antigravity CLI。可选择带有效 Google 签名的 agy.exe 或 antigravity.exe。仅安装 Gemini 网页或桌面应用可能没有该命令。
- DeepSeek 在「登录开放平台」创建密钥，回到 Trio 点「设置 API Key」。密钥在 Windows 原生窗口输入。
- 自定义 API 需要兼容 OpenAI Chat Completions。填写名称、模型 ID、基础地址，如 https://example.org/v1 。密钥按完整基础地址分别保存。本机回环地址可以用 HTTP，其他地址须用 HTTPS。检查连接仅查询 /models，不支持列表的服务可能无法通过检查。

在「通用」为主持人、记录员和两位讨论者分配服务。只有 Codex 时将第二位讨论者也改为 Codex。只有 API 时将四个角色都改到可用的 API。点击「保存设置」后新建研讨。

## 试一场研讨

可以发送「比较两组等候时间，甲为 3、4、5 分钟，乙为 1、3、11 分钟。两位成员独立计算均值和极差，核对后给出建议。只使用题面，不查历史、不联网、不执行命令。」确认主持人的计划后点「确认并开始」。点击纪要中的序号可以回看发言，报告支持导出 Markdown。

Ctrl+N 新建，Ctrl+, 打开设置，Ctrl+F 查找原文或报告，Ctrl+Shift+F 查找研讨，Esc 返回。

## 数据与更新

- 讨论库、设置、工作目录及独立登录保存在 %LOCALAPPDATA%\Trio。API 密钥在 Keys 子目录，由当前 Windows 账户的 DPAPI 加密。讨论库和导出的报告为明文，请勿公开整个数据目录。没有自动从 Mac 复制数据或凭据。
- 默认关闭历史、命令与实验。启用查阅历史后，对应内容可能交给选中的模型。客户端历史的可用性取决于本机索引格式和授权。侧边对话不进入公开纪要。
- 左下角「更新」可前往 GitHub 发行页。先等任务结束并保存草稿，再退出应用，核对新版 Windows ZIP 并解压到新文件夹。当前用户的数据会沿用。不要覆盖旧目录或混用两个版本的文件。
- 本机离线自检可在 Trio.exe 所在目录的 PowerShell 里运行以下命令。它会短暂打开独立测试窗口，使用临时讨论库和虚构密钥，不登录、不调用模型。退出码 0 表示自检通过。

    (Start-Process -FilePath .\Trio.exe -ArgumentList '--self-test' -Wait -PassThru).ExitCode

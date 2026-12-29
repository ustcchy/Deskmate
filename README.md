# Trio

一位主持人，两位研究搭档。先商量议程，再独立调研、交叉核验，最后交给你一份能回到原文的报告。记录员只整理公开发言。

**[下载最新版 · Mac（Apple 芯片）](https://github.com/ustcchy/Deskmate/releases/latest/download/Deskmate-macOS-arm64.zip)**　[所有版本](https://github.com/ustcchy/Deskmate/releases)　[安装与登录](安装说明.md)　[研讨指南](docs/主持人研讨.md)

## 安装与更新

适用于 Apple 芯片的 Mac，需要 macOS 13 或更新版本。解压后把 **Trio.app** 拖到「应用程序」再打开。应用已编译并内置 Python，无需安装编译工具。应用使用本机签名，未经 Apple 公证，首次打开可能出现系统提示。暂未提供 Windows 版。

左下角点「更新」查看 GitHub 正式版。4.3 起，确认后直接下载已编译的应用并校验、重启。4.1 和 4.2 的旧更新器仍需在本机编译这次升级。升级沿用当前讨论库和设置。分享给朋友请用上方下载链接，原独立版用户请用「更新」或选择 [Local 包](https://github.com/ustcchy/Deskmate/releases/latest/download/Deskmate-Local-macOS-arm64.zip)。

## 开始第一场研讨

1. 打开左下角「设置」。在左侧选择「模型与连接」，登录、检查连接、填写各 Agent 的默认能力。在「通用」里安排主持人、两位成员和记录员。
2. 点击「新建研讨」，首次发言前可选「选择成员与分工」，单独调整这一场。默认是 Codex 主持，Codex 和 Gemini 讨论，GPT-6.2-Sol 记录。
3. 告诉主持人你的问题、材料和限制。核对计划与「开题材料」，确认后开始。可以随时点名、引用消息，或请主持人调整研讨名称。
4. 右侧查看统计和按议题折叠的会议纪要。点序号回到发言开头。点发言旁的星芒查看当时的「思考过程」，包括公开摘要、任务进度、耗时与用量。「侧边对话」单独提问，「议程」查看当前议题与分工。报告生成后，点顶部「完整报告」在中间对话区阅读，可按目录跳转、用 ⌘F 查找正文。点「返回对话」或按 Esc 切回。支持导出 Markdown。

## 账号与数据

- **Codex** 使用 ChatGPT.app 随附的 CLI 和应用独立的登录目录。**Gemini** 需要本机已安装 [Antigravity CLI](https://antigravity.google/docs/getting-started/?tab=cli)（`agy`）。Trio 不安装该客户端。检查连接不会发起模型对话。
- **DeepSeek** 提供[开放平台](https://platform.deepseek.com/api_keys)登录入口，通过 API Key 调用。**自定义 API** 支持 OpenAI 兼容的 Chat Completions，可填写名称、基础 URL、模型 ID 和密钥。密钥单独保存在本机 `~/Library/Application Support/Trio/config.json`（明文），重启和更新后沿用。请勿分享这个文件。旧版用户需在新版首次输入一次。
- 对应消息会发给所选服务，可能产生费用。只有信任服务时才选择它。API 成员只接收分配给本场角色的对话材料，无本地搜索、命令或跨会话历史工具。
- 本地数据库保存在 `~/Library/Application Support/Tongzhuo/`。旧独立版沿用 `Tongzhuo-Preview/`，两个库不会自动合并。请勿分享本机数据目录、凭据或草稿。

## 开发

`make prepare` 准备依赖，`make test-isolated` 使用临时签名包验证逻辑，`make test-web` 和 `make test-native` 覆盖浏览器与原生窗口，`make share` 编译并校验两个版本的 Mac 应用。网页测试需要 Playwright 和 Chrome。详见[项目管理](docs/项目管理.md)和[版本记录](CHANGELOG.md)。

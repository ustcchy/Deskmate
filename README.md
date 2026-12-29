# Trio

一位主持人，两位研究搭档。先商量议程，再独立调研、交叉核验，最后交给你一份能回到原文的报告。记录员只整理公开发言。

**[下载最新版 · Mac（Apple 芯片）](https://github.com/ustcchy/Deskmate/releases/latest/download/Deskmate-macOS-arm64.zip)**　[所有版本](https://github.com/ustcchy/Deskmate/releases)　[安装与登录](安装说明.md)　[研讨指南](docs/主持人研讨.md)

## 安装与更新

支持 Apple 芯片的 Mac，需 macOS 13 或更新版本。下载的是源码安装包。解压后双击 **安装 Trio.command**。首次使用会联网准备依赖并在本机编译。若提示安装 Apple 命令行工具，安装后重新双击。暂未提供 Windows 版。

已经装过 4.1 或更新版本的用户可在应用内点「更新」。确认版本后，客户端会从 GitHub 下载并核验源码，在本机编译、签名、重启。升级沿用原讨论库、登录目录和设置。4.2 暂时隐藏聊天入口，原聊天数据与代码保留。GitHub 仓库名和下载链接继续沿用 Deskmate。

## 开始第一场研讨

1. 打开左下角「全局设置」。在各 Agent 页面登录、检查连接、填写默认能力。在「通用」里安排主持人、两位成员和记录员。
2. 点击「新建研讨」，首次发言前可选「选择成员与分工」，单独调整这一场。默认是 Codex 主持，Codex 和 Gemini 讨论，GPT-6.2-Sol 记录。
3. 告诉主持人你的问题、材料和限制。核对计划与「开题材料」，确认后开始。可以随时点名、引用消息，或请主持人调整研讨名称。
4. 右侧查看统计和按议题折叠的会议纪要。点击序号回到原文。「侧边对话」单独提问，「研讨要求」查看当前安排。结束后可导出 Markdown。

## 账号与数据

- **Codex** 使用 ChatGPT.app 随附的 CLI 和应用独立的登录目录。**Gemini** 使用 Antigravity CLI 登录。检查连接不会发起模型对话。
- **DeepSeek** 提供[开放平台](https://platform.deepseek.com/api_keys)登录入口，通过 API Key 调用。**自定义 API** 支持 OpenAI 兼容的 Chat Completions，可填写名称、基础 URL、模型 ID 和密钥。密钥保存在 macOS 钥匙串。
- 对应消息会发给所选服务，可能产生费用。只有信任服务时才选择它。API 成员只接收分配给本场角色的对话材料，无本地搜索、命令或跨会话历史工具。
- 本地数据库保存在 `~/Library/Application Support/Tongzhuo/`。旧独立版沿用 `Tongzhuo-Preview/`，两个库不会自动合并。请勿分享本机数据目录、凭据或草稿。

## 开发

`make prepare` 准备依赖，`make test-isolated` 使用临时签名包验证逻辑，`make test-web` 和 `make test-native` 覆盖浏览器与原生窗口，`make share` 生成源码安装包。网页测试需要 Playwright 和 Chrome。详见[项目管理](docs/项目管理.md)和[版本记录](CHANGELOG.md)。

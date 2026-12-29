# Trio 5.0.2

一位主持人，两位研究搭档。先商量议程，再独立调研、交叉核验，最后交给你一份能回到原文的报告。记录员只整理公开发言。

**[下载 Windows x64 版（ZIP）](https://github.com/ustcchy/Trio/releases/latest/download/Trio-Windows-x64.zip)**　[Windows 安装与登录](docs/Windows.md)　[发行说明与校验值](https://github.com/ustcchy/Trio/releases/latest)

适用于 **Windows 10 / 11 x64**。完整解压后双击 `Trio 5.0.2\Trio.exe`，无需另装 Python。需要 .NET Framework 4.8 和 WebView2 Evergreen。Windows 版由 Mac 交叉编译，尚未在 Windows 实机上验证，未做发布者签名。可按[说明](docs/Windows.md#数据与更新)运行离线自检。

**[下载 Mac 版（DMG）](https://github.com/ustcchy/Trio/releases/latest/download/Trio-macOS-arm64.dmg)**　[Mac 安装与登录](安装说明.md)　[研讨指南](docs/主持人研讨.md)

适用于 **Apple 芯片的 Mac，macOS 13 或更高版本**。双击 DMG，把 **Trio** 拖到「应用程序」，推出磁盘映像后打开。原独立版用户请选 [Trio Local](https://github.com/ustcchy/Trio/releases/latest/download/Trio-Local-macOS-arm64.dmg)，沿用原来的讨论库。

两端共用研讨流程和[两个测试样例](#测试样例)。只有 Codex 也能开会。以下安装和更新步骤适用于 Mac，Windows 请看[专用指南](docs/Windows.md)。

## 让 Codex 帮你装好 Mac 版

把下面这段复制给**这台 Mac 上的 Codex**。想用特定服务，可以在末尾补一句，例如「我只用 Codex」或「第二位讨论者用 DeepSeek」。

```text
请阅读 https://github.com/ustcchy/Trio/blob/main/README.md ，按里面的步骤在这台 Mac 上安装并配置 Trio。
先检查系统、已有安装和可用客户端。首次安装用 GitHub 最新正式版的普通 DMG，核对 SHA-256、签名和版本。已有安装先确认普通版或 Local 版，保留设置和讨论库。4.4.2 及以前用对应 DMG 升级一次，4.4.3 起走应用内更新。
首次配置优先用 Codex 主持和记录，讨论者用 Codex 和 Gemini。如果没有可用的 agy，就先用两个 Codex，不额外安装 Gemini。没有 Codex 时先告诉我可选方案。
请完成你能操作的配置和连接检查。需要我登录、输入密钥或确认系统提示时告诉我点哪里。不要读取或复制凭据，不要修改我的全局客户端配置。
保留原有授权。首次配置不要开启记忆与历史、命令或实验。保存后核对四个角色，停在发言前，不替我发消息或调用模型测试。
最后告诉我安装位置、版本、四个角色用的服务、各项检查结果和还需我完成的步骤。
```

如果 Codex 没有操作 Mac 窗口的权限，它仍可完成本机检查、下载和校验，再按下文引导你点击。浏览器授权和密钥输入由本人完成，**请勿把密钥发给 Codex**。

## 1. 检查并安装

先看「关于本机」里的芯片与系统版本。已有 Trio 或同桌的用户请先看下方的「更新与数据」，避免装到另一个讨论库。

1. 下载 [Trio-macOS-arm64.dmg](https://github.com/ustcchy/Trio/releases/latest/download/Trio-macOS-arm64.dmg)。首次使用选择普通版。无需下载源码、配置 MCP 或安装开发工具。
2. 核对 DMG 的 SHA-256 与[同一版本发行说明](https://github.com/ustcchy/Trio/releases/latest)中的对应文件一致。双击打开磁盘映像，里面有应用和「应用程序」快捷方式。校验失败时停止安装。
3. 将 **Trio.app** 拖到「应用程序」，等待复制完成后推出磁盘映像，从「应用程序」打开 Trio。也可复制到个人的 `~/Applications/`。遇到同名应用先核对已有版本，保留原文件。
4. Trio 使用本机签名，未经 Apple 公证。若首次打开提示无法验证开发者，确认来源可信后由本人按 [Apple 的说明](https://support.apple.com/zh-cn/102445)操作。不要关闭系统安全检查。

<details>
<summary>给 Codex 的只读检查命令（可展开）</summary>

在 Mac 本机运行。第一项输出 `1` 或 `arm64` 表示支持 Apple 芯片版本。若命令受限或终端使用 Rosetta 转译，请看「关于本机」中的芯片。缺少某个客户端只影响对应服务。

```sh
/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null || /usr/bin/uname -m
/usr/bin/sw_vers -productVersion
/bin/df -h "$HOME"
cli="/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
if test -x "$cli"; then echo "找到 Trio 使用的 Codex"; else echo "请检查 ChatGPT.app"; fi
if command -v agy >/dev/null || test -x "$HOME/.local/bin/agy"; then echo "找到 agy 候选，仍需在 Trio 检查连接"; else echo "可手选 agy 或先用两个 Codex"; fi
```

在下载目录运行。核对校验值后再挂载。以下以普通版、挂载点 `/Volumes/Trio` 为例，若名称有数字后缀，按挂载命令的实际输出调整。普通版的应用标识应为 `local.tongzhuo.Desk`，版本应与发行标签去掉开头的 `v` 后一致。签名检查用于校验包的完整性。

```sh
/usr/bin/shasum -a 256 Trio-macOS-arm64.dmg
/usr/bin/hdiutil verify Trio-macOS-arm64.dmg
# 核对通过后
/usr/bin/hdiutil attach -readonly -nobrowse Trio-macOS-arm64.dmg
app="/Volumes/Trio/Trio.app"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
/usr/bin/plutil -extract CFBundleIdentifier raw -o - "$app/Contents/Info.plist"
/usr/bin/plutil -extract CFBundleShortVersionString raw -o - "$app/Contents/Info.plist"
# 复制完成后
/usr/bin/hdiutil detach "/Volumes/Trio"
```

</details>

## 2. 接入要用的服务

打开左下角 **设置 → 模型与连接**。只配置实际使用的服务，窗口较窄时用右上角箭头横向查看。已有登录先点「检查连接」。

| 服务 | 准备与配置 | 检查方式 |
| --- | --- | --- |
| **Codex** | 将 [ChatGPT 桌面版](https://chatgpt.com/download/)放在 `/Applications/ChatGPT.app`。Trio 使用它附带的 Codex CLI 和独立登录目录。点「登录」，在浏览器授权后返回 Trio。 | 点「检查连接」验证登录与账户额度，成功显示「登录验证通过」。 |
| **Gemini** | 需要本机已有 [Antigravity CLI](https://antigravity.google/docs/getting-started/?tab=cli) 的 `agy`。常见位置为 `~/.local/bin/agy`。找不到时点「选择 agy」，选 Google 签名的可执行文件，再点「登录」完成授权。 | 「检查连接」验证 Antigravity 登录状态。Trio 不会自动安装它，单独的 `gemini` 命令不能代替 `agy`。 |
| **DeepSeek** | 点「登录开放平台」，在[官方控制台](https://platform.deepseek.com/api_keys)创建密钥。回到 Trio 点「设置 API Key → 粘贴 → 保存密钥」。登录网页后仍需保存密钥。 | 「检查连接」查询模型列表并检查 `deepseek-flash`。在「通用」中可选 `deepseek-flash` 或 `deepseek-v4-pro`。[官方文档](https://api-docs.deepseek.com/zh-cn/) |
| **自定义 API** | 选择兼容 OpenAI Chat Completions 的服务，填写名称、模型 ID 和基础地址。按需点「设置 API Key」，密钥按地址保存。 | 「检查连接」查询 `/models` 并查找填写的模型 ID。成功显示「连接正常，已找到模型」。 |

**自定义 API 示例**　假设服务商给出的生成地址是 `https://example.com/v1/chat/completions`，基础地址就填 `https://example.com/v1`。换成你的真实地址和模型 ID，不要在地址里放密钥。远程地址要求 HTTPS，本机回环地址也可用 HTTP。服务必须直接响应，Trio 会拒绝重定向。

「密钥已保存」表示密钥已写入本机，重启和更新后沿用。其他字段要点「保存设置」。连接检查不发送研讨内容，也不会请求模型生成答案。部分兼容服务只提供 `/chat/completions`，这种情况下模型列表检查可能失败。实际研讨会向对应服务发送材料并消耗额度。

## 3. 选好四个角色

回到 **设置 → 通用**，为每个角色选择 Agent、模型和思考强度。一个账号可以承担多个角色，各角色使用独立会话。按实际可用服务选一行。

| 手头的服务 | 主持人 | 第一位讨论者 | 第二位讨论者 | 记录员 |
| --- | --- | --- | --- | --- |
| 只有 Codex | Codex | Codex A | Codex B | Codex |
| Codex 和 Gemini（默认） | Codex | Codex | Gemini | Codex |
| Codex 和 DeepSeek | Codex | Codex | DeepSeek | Codex |
| 只有 Gemini | Gemini | Gemini A | Gemini B | Gemini |
| 只有 DeepSeek | DeepSeek | DeepSeek A | DeepSeek B | DeepSeek |
| 只有兼容 API | 自定义 API | 自定义 API | 自定义 API | 自定义 API |

- **只有 Codex** 时，把默认的 Gemini 那一栏改成 Codex 即可。两位都选 Codex 后，界面会自动区分 A、B。记录员可选 GPT-6.2-Sol 低思考强度，如列表中没有就选账户可用的模型。
- **使用自定义 API** 时，先填好名称、模型 ID 和基础地址并保存，再回到「通用」选择你填的名称。API 的思考强度由服务端决定。
- **分工**可在「模型与连接」里调整默认能力。Codex 和 Gemini 都能参与文献调研，主持人参考专长灵活安排。自定义 API 的默认能力可以留空。
- **权限**从第一条筹备消息起按每个角色的设置生效。首次安装时，主持人和两位讨论者默认开启「联网搜索」。需要时可单独开启「记忆与历史」并选择可查范围。历史、命令和实验默认关闭，显卡范围留空。API 成员没有本机历史、搜索或命令工具，记录员仅整理公开发言。
- 点 **保存设置 → 新建研讨**。已建的研讨保留原配置。首次发言前可点「选择成员与分工」单独调整这一场。

## 4. 确认配置并开始

**不调用模型的验收**　重新打开「设置」核对选择是否保留，逐一检查用到的服务。新建研讨后在右侧「统计」核对四个角色和模型，停在输入框为空的界面。连接通过只说明对应检查成功，尚未验证真实生成。

## 测试样例

在 Trio 里点 **新建研讨**，任选一段复制到主对话发给主持人。发送就会使用模型额度。先看主持人的计划和开题材料，点 **确认并开始** 后两位讨论者才会收到任务。

### 样例一 · 午餐排队（首次推荐）

只需下面的虚构数据。无需搜索网页、读取历史或运行命令。

```text
午休时间很紧，哪个窗口等餐更快、更稳定？
甲最近三次等待 4、5、6 分钟，乙是 2、4、12 分钟。
请两位成员分别比较平均等待时间和波动范围，互相核对一次，再用三句话给出建议和局限。
只用题面数据，不搜索网页、不查历史、不执行命令。
```

**核对结果**　甲平均 5 分钟、极差 2 分钟，乙平均 6 分钟、极差 10 分钟。按这三次记录，甲更快也更稳，但样本少，不能保证下次也更快。

### 样例二 · 未来半年 AI 发展趋势（联网，约 20 分钟）

在「选择成员与分工」里检查两位讨论者都能联网，例如 Codex 和 Gemini。开场先看主持人的计划里有没有写明 **约 20 分钟、两份独立初稿、三轮交锋**。计时从「确认并开始」算起。到点会提醒主持人收尾，实际时长取决于检索和回复速度。

```text
未来半年，哪两项 AI 变化最可能改变普通人的日常？哪一项热门预测可能被高估了？

请主持一场约 20 分钟的研讨。开场用几句话说清计划，等我确认。可查公开网页，不查个人历史，不执行命令。
开会后请两位成员各自查找至少两份近 90 天的一手资料，独立提交初稿。各举一个具体使用场景，写明当前能做到什么、半年后可能有什么变化，以及最可能让预测落空的条件。

初稿交齐后安排三轮交锋，每轮两人各发言一次，轮换谁先说。围绕最有争议的判断追问，不要重复初稿。
第一轮，互查对方最关键的原始来源。它证明了什么？哪些结论还只是推测？
第二轮，找反例。假如价格、可靠性或可用地区没有改善，对方的判断还成立吗？请对方回应最强的质疑。
第三轮，双方各自说明保留、下调或放弃了哪项预测，给出理由和能让自己改判的新证据。分歧可以保留。

请把最后约 3 分钟留给总结。报告控制在 800 字以内，列出两项最值得关注的变化和一项被高估的预测。
每项分清事实和推断，附原文链接、发布日期、双方分歧，以及半年后可复查的指标、门槛和日期。无法核实就标明。
```

**核对过程**　看两份初稿能否追溯到原始资料，三轮交锋中能否找到双方的六次回应，最后的报告有没有说明哪些质疑改变了判断、半年后如何核验。

点「会议纪要」中的序号可回到对应发言开头。点发言旁的星芒可查看公开摘要与进度。结束后点「完整报告」阅读，按 ⌘F 搜索，按 Esc 返回。报告支持导出 Markdown。更多操作见[主持人研讨指南](docs/主持人研讨.md)。

## 常见问题

| 现象 | 建议 |
| --- | --- |
| 终端里能运行 Codex，Trio 仍提示「未找到客户端」 | 用上面的命令核对 ChatGPT.app 内置 CLI 的完整路径。只在 PATH 中安装独立 CLI 无法满足当前版本的要求。 |
| Codex 提示 401 或需要重新登录 | 在 Trio 内重新登录再检查连接。不要复制其他客户端的登录文件。 |
| Gemini 提示「未找到 agy」或「连接中断」 | 核对所选文件和签名，检查系统网络与代理，再检查连接。暂时不可用时可先改为两个 Codex。 |
| API 提示模型不存在或密钥无效 | 核对模型 ID、基础地址、账户权限和余额。改变地址后检查该地址是否已保存密钥。 |
| 保存后这一场仍是旧成员 | 设置影响新研讨。新建一场，或在首次发言前调整「选择成员与分工」。 |

## Mac 更新与数据

- **从 4.4.2 或更早版本升级**　仓库已更名，原更新器可能无法查到新版本。请先保存草稿、等任务结束并按 ⌘Q 退出旧版，再用对应的 DMG 手动安装一次。
- **普通版与独立版**　普通版安装 [Trio.app](https://github.com/ustcchy/Trio/releases/latest/download/Trio-macOS-arm64.dmg)。原独立版（包括旧的「同桌试用」）请安装 [Trio Local.app](https://github.com/ustcchy/Trio/releases/latest/download/Trio-Local-macOS-arm64.dmg)。它们分别使用 `~/Library/Application Support/Tongzhuo/` 和同级的 `Tongzhuo-Preview/`，讨论库不会自动合并。
- **后续更新**　4.4.3 起点左下角「更新」，确认后从 [GitHub 正式版](https://github.com/ustcchy/Trio/releases)下载并校验对应的预编译 ZIP，无需自己解压或编译。新安装更新后通常位于 `~/Applications/Trio/` 或 `~/Applications/Trio Local/`，老用户沿用原安装目录。旧快捷方式可能仍指向旧副本。
- 两个版本共用 `~/Library/Application Support/Trio/config.json`，API 密钥在本机**明文保存**。请勿上传或分享密钥文件、讨论库和登录目录。4.3.2 及更早版本的钥匙串条目不会自动迁移，升级后需要在应用里重新保存一次。

## 开发

Windows 版运行 `make windows` 生成 x64 ZIP 和 SHA-256。构建机需要 Python 与 .NET 8 运行时。可用 `make test-windows-web` 在模拟的 WebView2 消息通道上验证研讨。Windows 实机自检使用 `Trio.exe --self-test`。

`make prepare` 准备依赖，`make test-isolated` 使用临时签名包验证逻辑，`make test-web` 和 `make test-native` 覆盖浏览器与原生窗口，`make share` 编译并校验两个版本的 Mac 应用。网页测试需要 Playwright 和 Chrome。详见[项目管理](docs/项目管理.md)和[版本记录](CHANGELOG.md)。

# Gemini 查阅自己的 Antigravity 历史

同桌 3.1 保持现有 Gemini 记忆功能，只用 Antigravity 知识库。下面是对桌面对话检索的可行性判断，尚未接入应用。范围限于 Antigravity，未涉及 Gemini 网页端。

## 结论

可以做出「按标题或关键词找以前聊过的内容」的体验。建议先支持有明确归属的会话和可核对的问答片段。桌面端索引可能滞后，部分对话没有可对应的项目，暂时无法承诺找全一个项目的每一轮原文。

## 官方接口

| 入口 | 能力与限制 |
| --- | --- |
| 桌面搜索和 CLI 选择器 | 桌面应用可搜全文。CLI 的 `/resume` 选择器按标题、首问开头或编号过滤。[Google 搜索说明](https://antigravity.google/docs/search/) |
| `/resume → Other` | 选择桌面对话并确认后，CLI 导入一份副本，包含上下文和工具轨迹，适合手动接续。[Google 导入说明](https://antigravity.google/docs/cli/commands/resume/) |
| `agy acp` | 能列出和加载 CLI 会话，不能直接加载桌面 App 和 IDE 的会话。不过，调用方可以只给当前会话注册一个 stdio MCP 服务，无需改全局配置。[Google ACP 会话与工具](https://antigravity.google/docs/ide/extensions/acp/#sessions) |
| 同桌使用的 `stream-json` | 每个输入执行一轮。可以由同桌先查找相关片段，在当前请求里提供给 Gemini。若要由 Gemini 自主发起多次检索，需另接工具协议或执行后续请求。[Google 无界面模式](https://antigravity.google/docs/cli/headless/#stream-prompts-from-stdin) |

同桌随包的 Antigravity CLI 1.6.4 在独立临时目录下能够完成 ACP 初始化，并声明了列举、加载和恢复会话等能力。此检查没有登录、请求模型或导入桌面对话。

## 本机索引

桌面端的 `~/.gemini/antigravity/conversation_summaries.db` 有会话目录和全文索引。抽查的搜索结构版本为 3。以下来自本地表结构和聚合检查，Google 没有承诺这些内部字段保持稳定。

- `conversation_summaries` 提供会话编号、标题、项目、工作区、父会话和更新时间。授权应先从仍在目录里的顶层会话开始。只留在搜索索引里的孤立记录不能返回。
- `conversations_fts` 有分块范围、归档标记、用户和助手各自的正文及步骤字节偏移。可以按步骤定位匹配段落。需要排除元数据块、空白段和无法校验的偏移。偏移按 UTF-8 字节计算，不能直接作字符下标。
- 索引最后一步有时早于目录的步骤数。由此不能判断缺的是正文、工具事件还是其他步骤。输出应标注索引范围，避免把片段当作完整对话。若无法区分可见答复与内部事件，跳过该段。
- 项目标识有时无法匹配本机项目配置，工作区也可能为空。指定项目时只接受明确匹配的会话。归属不明的记录需要单独授权，不能按相似标题归类。

## 建议的接入顺序

1. 同桌提供独立的 Gemini 历史开关。只在用户要求时，按授权范围从本机桌面索引查找标题和关键词。只将少量可验证的命中片段发给 Gemini。沿用现有客户端和工作目录，不改变公共聊天工具。
2. 若要由 Gemini 自己反复搜索和翻页，验证 ACP 下只为这条 Gemini 会话挂载一个专用的只读工具。每次查阅都核对身份、当前轮次和授权范围。现有客户端默认禁止 MCP，不能直接放开所有服务。[Google 权限规则](https://antigravity.google/docs/permissions/?tab=cli)
3. 上线前用虚构的桌面对话核对中文分词、检索覆盖、步骤顺序、归档和已删除记录、权限撤回及重连。保持查询原文与群聊、Codex、统计和导出隔离。只有经发言规则发布的答复进入群聊。

# Persona Atlas

> 当前状态：首个产品版本 `v0.1.0` 已启动，产品设计已获批准，技术方案与验收基线已经通过第 6 轮独立审查，正等待用户人工确认；尚无已批准的技术方案或产品代码。

Persona Atlas 基于人物公开或已授权的书籍、文章、访谈等资料，构建有证据、可追溯、能够呈现观点演变的人物思想模型。

## 文档导航

- [产品定位与演进](docs/product.md)：产品问题、原则、长期路线和跨版本成功标准的唯一活动标准源。
- [当前版本](docs/versions/current/README.md)：`v0.1.0` 的目标、状态和版本文档入口。
- [项目协作与治理规范](AGENTS.md)：任务分级、设计、实现、验收、复盘、文档和版本管理规则。

## 当前阶段

当前活动版本是 `v0.1.0`，位于 `version/v0.1.0` 分支。产品设计和项目级有限补查原则已经于 2026-10-07 获得用户批准；当前进入技术方案讨论，还没有已经批准的技术架构或可运行代码。

技术方案采用 Windows 优先的 Tauri 桌面外壳、React/TypeScript 界面、本地 Python 后台、SQLite 语料索引和集中管理的 OpenAI 格式 LLM 接入。六轮独立技术审查已经补齐端到端数据、语料、证据、安全和验收缺口；第 6 轮未发现新的阻断或重要问题，当前只等待用户同时批准 `implementation.md` 与 `acceptance.md`。批准前不开始产品实现。

## 当前结构

```text
persona-atlas/
├─ README.md          # 项目入口和当前状态
├─ AGENTS.md          # 项目协作与治理规范
└─ docs/
   ├─ product.md      # 产品定位、原则和跨版本演进路线
   └─ versions/
      └─ current/
         ├─ README.md          # 当前版本入口与状态
         ├─ design.md          # 已批准的产品设计
         ├─ implementation.md  # 待审查的技术方案
         ├─ acceptance.md      # 待审查的验收基线
         ├─ development-log.md # 过程、审查、问题与解决证据
         └─ assets/            # 已审视觉方向稿
```

工程规范、经验和复盘文件继续按 `AGENTS.md` 规定的触发条件创建，不提前建立空文档。

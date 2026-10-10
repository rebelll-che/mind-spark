# Persona Atlas

> 当前状态：首个产品版本 `v0.1.0` 正在推进；项目级 `PD-003` 与版本设计已于 2026-10-10 获得批准，正在重写技术方案和验收标准，产品代码尚未形成。

Persona Atlas 基于人物公开或已授权的书籍、文章、访谈等资料，构建有证据、可追溯、能够呈现观点演变的人物思想模型。

## 文档导航

- [产品定位与演进](docs/product.md)：保存当前有效的产品定位、问题定义、产品原则、长期路线和跨版本成功标准。
- [当前版本](docs/versions/current/README.md)：`v0.1.0` 的目标、状态和版本文档入口。
- [项目协作与管理规则](AGENTS.md)：任务分级、设计、实现、验收、复盘、文档和版本管理规则。
- [项目管理方法变更记录](docs/management-log.md)：说明重要管理方法为什么调整、想解决什么、实际改了什么以及结果怎样。

## 当前阶段

当前活动版本位于 `version/v0.1.0`（当前版本开发分支）。用户于 2026-10-10 批准了项目级 `PD-003` 与版本设计 commit `23bc600`：同一个 Agent 循环决定搜索或回答，工具响应只是中间步骤，回答完成后只保留生成证据卡片所需的依据匹配。

第 15 轮独立技术复核后的旧候选未获批准。`implementation.md` 和 `acceptance.md` 当前仍为 `Draft`，接下来将按已经批准的简化 Agent 行为整体重写并重新审查。技术门禁通过前不开始产品实现。

## 当前结构

```text
persona-atlas/
├─ README.md               # 项目入口和当前状态
├─ AGENTS.md               # 当前有效的项目协作与管理规则
└─ docs/
   ├─ product.md           # 产品定位、原则和跨版本演进路线
   ├─ project-decisions.md # 跨版本的重要产品决定
   ├─ management-log.md    # 项目管理方法的重要变更
   └─ versions/
      └─ current/
         ├─ README.md          # 当前版本入口与状态
         ├─ design.md          # 正在审议的首版产品设计修订
         ├─ implementation.md  # 等待重写的技术方案草案
         ├─ acceptance.md      # 等待重写的验收标准草案
         ├─ development-log.md # 当前版本的重要变更
         └─ assets/            # 已审视觉方向稿
```

工程规范、经验和复盘文件继续按 `AGENTS.md` 规定的触发条件创建，不提前建立空文档。

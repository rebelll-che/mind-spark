# Persona Atlas

> 当前状态：首个产品版本 `v0.1.0` 正在实现；项目级 `PD-004`、本轮产品设计、技术方案和验收标准已于 2026-10-11 获用户批准。项目骨架已进入版本分支；材料转换、正式 Markdown 校验和本地索引已完成独立审查，等待集成。整个版本尚未完成验收。

Persona Atlas 基于人物公开或已授权的书籍、文章、访谈等资料，构建有证据、可追溯、能够呈现观点演变的人物思想模型。

## 文档导航

- [产品定位与演进](docs/product.md)：保存当前有效的产品定位、问题定义、产品原则、长期路线和跨版本成功标准。
- [当前版本](docs/versions/current/README.md)：`v0.1.0` 的目标、状态和版本文档入口。
- [项目协作与管理规则](AGENTS.md)：任务分级、设计、实现、验收、复盘、文档和版本管理规则。
- [项目管理方法变更记录](docs/management-log.md)：说明重要管理方法为什么调整、想解决什么、实际改了什么以及结果怎样。

## 当前阶段

当前活动版本的集成分支是 `version/v0.1.0`。第一步项目骨架已合入该分支。第二步实现位于 `feat/v0.1.0/corpus-index`：候选 commit `676c378` 经过独立审查，四项会造成正文丢失、原文改变或索引失败的问题已在 commit `7b2d135` 修复，等待集成。用户于 2026-10-11 批准 commit `ca63de95f7cef414e42a4e5799cd81a39e8aafad` 中的 `PD-004`、本轮产品设计、技术方案和验收标准。近期真实工具消息继续留在会话上下文；最终回答在同一次响应中交付正文和依据关系；回答后不再调用模型做依据匹配。

第 16 至 21 轮独立技术复核通过的候选没有获得用户批准，后续人工审查发现其上下文和依据处理仍然过度复杂。commit `944d503` 记录的下一版候选也未获批准；人工审查继续发现 Agent 响应判断、搜索工具调用和材料片段编号没有收拢成最小且一致的方案。返工后的技术内容在 commit `86b2744` 完成独立复核，没有阻断、重要问题或新增建议；当前完整候选已经获得用户批准，可以进入实现。

## 当前可运行内容

当前代码完成了批准实现顺序的前两步，还不是完整产品。使用 Python 3.12 在 PowerShell 中运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m persona_atlas.main
```

运行现有测试：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

维护者可以把一份来源文件转换成待人工检查的 Markdown 草稿：

```powershell
.\.venv\Scripts\persona-atlas-corpus.exe convert <来源文件> <输出.md>
```

检查完成并按批准格式组成完整语料包后，可以校验九部必需作品并生成本地索引：

```powershell
.\.venv\Scripts\persona-atlas-corpus.exe prepare <语料包目录>
```

仓库目前不包含九部真实作品。以上是项目维护命令，不是普通用户需要操作的应用功能。

## 当前结构

```text
persona-atlas/
├─ README.md               # 项目入口和当前状态
├─ AGENTS.md               # 当前有效的项目协作与管理规则
├─ pyproject.toml          # Python 项目、依赖和测试配置
├─ src/persona_atlas/      # 当前产品代码
├─ tests/                  # 自动测试
└─ docs/
   ├─ product.md           # 产品定位、原则和跨版本演进路线
   ├─ project-decisions.md # 跨版本的重要产品决定
   ├─ management-log.md    # 项目管理方法的重要变更
   └─ versions/
      └─ current/
         ├─ README.md          # 当前版本入口与状态
         ├─ design.md          # 已批准的当前产品设计
         ├─ implementation.md  # 已批准的当前技术方案
         ├─ acceptance.md      # 已批准的验收标准，等待实现后执行
         ├─ development-log.md # 当前版本的重要变更
         └─ assets/            # 已审视觉方向稿
```

工程规范、经验和复盘文件继续按 `AGENTS.md` 规定的触发条件创建，不提前建立空文档。

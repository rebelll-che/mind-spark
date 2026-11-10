# 项目技术与开发规范

本文件保存Mind Spark跨版本采用的技术工作方法。当前实现见[architecture.md](architecture.md)，重要决定见[project-decisions.md](project-decisions.md)。

## 1. 原著维护与两个项目的边界

原著、阅读附件、外置Skill指令与导读的唯一维护源已迁入独立[marxism-skill仓库](https://github.com/rebelll-che/marxism-skill)。材料选择、可靠全文确认、转换与简化检查的当前规则见该仓库[AGENTS.md](https://github.com/rebelll-che/marxism-skill/blob/main/AGENTS.md)，本项目不再维护另一份同职责流程。

常用工作目录下，两个仓库同级：`mind-spark/`保存应用，`marxism-skill/`保存原著与Skill。作品在Skill的`marxism-sources/references/works/`下按作者存一份；主题通过导读引用，不复制正文。历史下载、候选与检查缓存保存在Skill仓库忽略的`collection/`，旧收集清单不再决定活动选择。

原著修订在Skill仓库完成并提交，应用任务随后决定是否导入新快照。Skill新发布不等于应用已更新。应用不反向导出或维护第二套原著，不在运行时联网更新材料。

## 2. 从固定快照构建知识库

应用在`pyproject.toml`的`[tool.mind-spark.corpus]`记录材料仓库和明确Git提交。维护者先将Skill检出到该提交，再在应用仓库运行：

```powershell
.\.venv\Scripts\python.exe tools/build_local_corpus.py
```

默认读取同级`../marxism-skill/marxism-sources`；其他位置通过`--skill-directory`显式指定。构建前确认实际HEAD与指定提交一致、Skill安装目录无未提交改动，不从旧应用包或同名文件兜底。`--source-revision`可为明确测试或升级显式指定完整提交，最终产物记录实际SHA与原文摘要。

构建读取Skill选定的Markdown与实际引用附件，复制到独立临时产物，建立现有小块索引和原文块。manifest记录材料集合、来源Git提交及摘要。检查SQLite、作品集合和离线搜索后，才用于应用打包；生成路径只打印为`LOCAL_PACKAGE`，不会自动覆盖安装或用户数据。应用普通使用者不需要收集和转换材料。

## 3. Markdown输入快照的含义

每份Skill Markdown的完整原字节保存到应用包`originals/<真实SHA256>.md`，作为可核验的编译输入。编译后的`works/`仅将`source_file`、`source_sha256`改为这份输入快照；其他头部信息、正文、BOM和换行保持。原有公共来源、版本、作者及文献性质保留。

该快照是Markdown编译输入，不冒称历史下载PDF。Skill原有转换原件位置与哈希仍保存在输入快照内；原下载文件留在材料维护工作区，不要求外部Skill使用者取得它们。快照自身不作为图片阅读页面，阅读使用保留相对附件路径的`works/`。

## 4. 验证和交付

材料来源改动需要核对范围、正文和附件；比较路径和文件哈希，不能只比数量。原著目录与生成章目由Skill工具验证，应用侧验证编译输入、正文、索引及打包。已完成的内容检查和真实查读可复用，不因目录迁移重跑整库校勘或收费问答。

现有安装仍使用随包固定知识库；更新来源提交和构建新包属于显式开发动作。历史消息、依据快照、Trace及Key不因代码仓库拆分而改写。源码启动和正式EXE都要遵守既定统一数据目录规则，不能因为工作目录改变就另建运行数据。

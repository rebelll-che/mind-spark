# 项目技术与开发规范

本文件保存Mind Spark跨版本采用的技术工作方法。当前实现见[architecture.md](architecture.md)，重要决定见[project-decisions.md](project-decisions.md)。

## 1. 原著维护与两个项目的边界

原著、阅读附件、外置Skill指令与导读的唯一维护源已迁入独立[marxism-skill仓库](https://github.com/rebelll-che/marxism-skill)。材料的收集、选材与转换由Skill仓库AGENTS.md管理；本项目只维护应用的导入、索引和交付规则。

常用工作目录下，两个仓库同级：`mind-spark/`保存应用，`marxism-skill/`保存原著与Skill。正式Skill位于材料仓库的`marxism-skill/`子目录，作品在其中`references/works/`按作者存一份；主题通过导读引用，不复制正文。该仓库自己的维护代码在maintenance/，本地来源资料在被Git忽略的collection/。

原著修订在Skill仓库完成并提交，应用任务随后决定是否导入新快照。Skill新发布不等于应用已更新。应用不反向导出或维护第二套原著，不在运行时联网更新材料。

## 2. 从固定快照构建知识库

应用在`pyproject.toml`的`[tool.mind-spark.corpus]`记录材料仓库和明确Git提交。维护者先将Skill检出到该提交，再在应用仓库运行：

```powershell
python tools/build_local_corpus.py
```

默认自动查找同级材料仓库内的`marxism-skill/`正式子目录，也兼容历史的仓库根目录Skill；其他位置通过`--skill-directory`显式指定。构建前确认实际HEAD与指定提交一致、Skill安装目录无未提交改动，不从旧应用包或同名文件兜底。`--source-revision`可为明确测试或升级显式指定完整提交，最终产物记录实际SHA与原文摘要。

构建读取Skill选定的Markdown与实际引用附件，复制到独立临时产物，建立现有小块索引和原文块。自v0.3.0起，同时从同一固定提交复制references/expression-guide.md和references/overview.md，分别放入包内guides/expression-guide.md与guides/marxism/overview.md。前者为共用表达方法，后者为当前马克思主义简介；两者不进入原著索引。指南必须已跟踪且可读取，不手改生成副本。manifest记录材料集合、来源Git提交及摘要。检查SQLite、作品集合和离线搜索后，才用于应用打包；生成路径只打印为`LOCAL_PACKAGE`，不会自动覆盖安装或用户数据。应用普通使用者不需要收集和转换材料。

## 3. Markdown输入快照的含义

每份Skill Markdown的完整原字节保存到应用包`originals/<真实SHA256>.md`，作为可核验的编译输入。应用导入时根据这份快照生成编译后`works/`的`source_file`、`source_sha256`，外置Skill无需提供这两个字段，旧头中的值也会替换为本地快照引用。缺少`text_status`时补为“原著文本”；缺少`checked_on`时补为本次导入的本地结构检查日期，不表示历史来源审查日期。已有状态说明与日期沿用；原有公共来源、版本、作者、文献性质及其他头部信息保留，正文原始字节、BOM和原有换行保持。

该快照是Markdown编译输入，不冒称历史下载PDF。旧版Skill头如提供转换原件位置与哈希，这些历史信息仍随完整输入快照保留；原下载文件留在材料维护工作区，不要求外部Skill使用者取得它们。快照自身不作为图片阅读页面，阅读使用保留相对附件路径的`works/`。

## 4. 验证和交付

材料来源改动需要核对范围、正文和附件；比较路径和文件哈希，不能只比数量。原著目录与生成章目由Skill工具验证，应用侧验证编译输入、正文、索引及打包。已完成的内容检查和真实查读可复用，不因目录迁移重跑整库校勘或收费问答。

现有安装仍使用随包固定知识库；更新来源提交和构建新包属于显式开发动作。历史消息、依据快照、Trace及Key不因代码仓库拆分而改写。源码启动和正式EXE都要遵守既定统一数据目录规则，不能因为工作目录改变就另建运行数据。


应用真实验收使用正式程序与日常会话库，具体规则见AGENTS.md第6.4节；不得因评测另建长期运行数据库或软件副本。离线单元测试使用的临时夹具随测试创建和清理，不成为用户需要区分的另一个环境。

离线测试在应用根目录运行`python -m pytest -q`，只使用临时样本，不需要真实模型请求。

源码转换工具的用法是`mind-spark-corpus convert "<来源文件>" "<新的输出.md>"`；输出为待检查稿，按工作区材料规则核对后再使用。

Windows打包使用`MindSpark.spec`。更新正式程序的命令和顺序见[当前实现方案](versions/current/implementation.md)：先在临时构建目录生成和核对新包，再替换正式`dist/MindSpark/`；用户始终使用正式入口。打包产物与语料授权范围在分发前核对。

## 5. 工作区迁移与资料保存

应用迁移保留本仓库的.git及工作修改；双仓一起迁移时按外层AGENTS.md保留目录关系。Git保存远程地址、分支和历史，迁移后核对状态再继续当前任务。

迁移时不复制`.venv/`（旧版本地环境，如存在）、`build/`、`.tmp/`、`.pytest-tmp/`、`.pytest_cache/`和`__pycache__/`；这些在新设备重建。当前仍使用的本机环境可以保留。Skill的collection只带当前作品的原件和必要记录，不搬未采用候选、重复稿和扫描页图。

| 内容 | 位置 |
| --- | --- |
| 当前原著 | Skill仓库的marxism-skill/references/works/ |
| 应用当前工作 | docs/versions/current/README.md |
| 原始验收证据 | artifacts/acceptance/<版本>/，不进入Git |
| 验收摘要 | 当前版本acceptance.md |
| 可重建的中间产物 | .tmp/，收尾时检查用途后清理 |

当前v0.3.0证据已从.tmp/v0.3.0-acceptance迁到artifacts/acceptance/v0.3.0，原v0.3.0-implementation中的核对文件在其implementation子目录。47份文件逐份哈希一致，原始内容没改；活动文档已更新引用，旧记录的路径按此对应。历史归档保持原样。

AppData、会话和Key不迁移，新设备重新创建。已无用途的产物及时清理，仍有引用或回退用途的先保留。

## 6. 迁移后的环境准备（由Agent执行）

先检查，能复用就复用；缺少Git或Python时按官方方式安装。需要本人登录或管理员操作时让用户完成该步，然后继续。当前项目按Windows和Python 3.12.x准备。

### 6.1 核对Git和认证

在应用仓库根目录执行：

```powershell
git --version
git status --short --branch
git rev-parse HEAD
git remote -v
```

确认分支、提交及未提交修改与迁移前一致。按实际任务使用远端，认证不影响本地工作时可以先开发。HTTPS复用Git Credential Manager或GitHub CLI的浏览器登录；SSH检查已有密钥，缺少时按官方说明配置，由用户完成必要账户授权。密码、Token和私钥不放入对话或项目文件。

`ssh -T git@github.com`成功时通常也返回1，应看认证提示中的账号。公开仓库的`git ls-remote`成功只说明能读取，不代表有写权限；提交和推送继续遵守已有授权。

参考：[GitHub认证](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-authentication-to-github)、[SSH验证](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/testing-your-ssh-connection)。

### 6.2 恢复Python环境

同机先检查现有环境（`conda env list`）。换设备后重建conda环境；已有失效环境先核对确属本项目且无进程占用，再移除。下面命令从应用根目录执行：

```powershell
conda create -n mind-spark python=3.12
conda activate mind-spark
python --version
python -m pip install -e ".[dev]"
python -m pip check
python -c "import sys, mind_spark, PySide6, langgraph, openai; print(sys.version); print(sys.executable)"
```

后续pip和测试都在已激活的`mind-spark`环境中运行`python`。conda默认源需先接受Anaconda服务条款，由用户本人决定；也可改用`-c conda-forge --override-channels`。项目要求Python 3.12.x（`pyproject.toml`限定`>=3.12,<3.13`），3.13及以上无法安装依赖。

在Claude桌面应用内运行的Agent，启动的程序写`AppData\Local`会被系统重定向到Claude自己的包目录，正式`MindSpark.exe`的数据路径检查会因此拒绝启动，并提示数据路径被重定向。这已实际验证。Agent直接运行EXE会失败；改用`explorer.exe "<EXE完整路径>"`，由系统的资源管理器进程启动，数据路径检查通过，应用日志出现`local database ready`（已验证）。

### 6.3 检查材料并继续任务

现有corpus-package的来源提交、作品集合和配套guides（表达指南与体系简介）均与应用要求一致时直接复用；缺失或不一致才按第2节构建，不重新收集原著。Skill有独立修改时保留现场，先说明与应用固定提交的差别。

报告仓库、Python依赖和材料的检查结果，继续当前已批准任务。这里只做必要的离线检查；新设备首次运行时配置Key，收费问答仍按用户授权执行。

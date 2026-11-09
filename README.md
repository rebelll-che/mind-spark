# Mind Spark

与思想对话，让新的想法产生火花。

Mind Spark 是一个基于思想家原始材料的对话应用：帮助初次接触的人理解一种思想，也让已有了解的人通过追问、讨论和质疑深入交流。它希望呈现材料中的思想，而不是冒充历史人物本人。

> 当前源码为 Windows 桌面内部原型 `v0.2.0` 验收候选，见[版本入口](docs/versions/current/README.md)。最近一次已发布版本为 [v0.1.0](docs/versions/v0.1.0/README.md)，以同名 Git 标签为准。应用安装包不上传Git；独立原著Skill可按下文生成，本轮没有自动公开发布。

## 当前能做什么

- 选择当前可用的“马克思主义”进行多轮问答，也支持一般交流；材料暂以马克思、恩格斯著作及相关合著的88份选文为主。
- 会话按思想体系收纳并可折叠，启动和新建时显示欢迎页；旧会话保留历史内容，后续按体系身份继续。
- Agent 根据问题与已有对话决定是否搜索本地材料，需要时继续查找，再组织回答；没有联网搜索。
- 回答用可点击角标关联原文，下方按材料去重展示依据卡片，查看作品和章节出处。
- 保存历史会话、回答依据和运行记录；支持长上下文压缩、取消和重试。开发者可查看每次模型请求、响应及工具执行的 Trace。

技术上使用 **Python + PySide6** 构建桌面界面，**SQLite + jieba + FTS5/BM25** 完成本地中文检索，由 **LangGraph** 组织模型和工具调用。先检索小块，再返回相关原文，详细机制见[当前实现方案](docs/versions/current/implementation.md)。

## 对外原著 Skill

现有材料也可供其他Agent独立阅读，外部Agent使用自己的文件检索能力。维护者准备好所选语料包后运行：

```powershell
.\.venv\Scripts\python.exe tools/export_knowledge_skill.py --corpus-package corpus-package
```

生成`dist/skills/marxism-sources/`及`dist/skills/marxism-sources.zip`。解压后将完整`marxism-sources`文件夹按目标Agent的Skill安装方式导入；包内含原文、书目和必要附件，不需要启动Mind Spark，也不包含应用索引、API Key或会话。仅复制`SKILL.md`会缺少资料。Git中的`skills/marxism-sources/SKILL.md`是使用约定的标准源，不是包含全文的独立分发包；正文仍以现有已选Markdown为准，不手工维护导出副本。

可以尝试提问：“使用marxism-sources，依据原著解释异化劳动与私有财产的关系，并给出作品和章节出处。”格式校验与本地文件可用性不等于所有外部Agent已经实测通过。材料持续更新遵循[工程规范](docs/engineering.md#5-markdown检查通过后的两个用途)。

完整Skill的`references/works/`按`marx/`、`engels/`、`marx-engels/`存原著；`catalog.md`定位作品，`reading-guide.md`给出问题与原著章节的阅读路径，自动生成的`chapters.md`提供完整标题层级及原文件行号；按需查找，不必整库加载。Agent使用自己的文件工具读取原文，再形成解释和可追溯引用。材料统一使用UTF-8；Windows命令行若显示乱码，请用UTF-8模式重读，例如`python -X utf8`，再核对引文。

## 快速开始（Windows 源码运行）

需要 Git、**Python 3.12.x** 和可用的在线模型 API Key；以下命令在 PowerShell 中执行。当前已有实机验证针对 Windows 11，不宣称其他系统已经适配。

**先了解一个限制：仓库不包含配套作品全文及其原始文件。** 新环境只有源码和 API Key 仍不能启动主界面，还需要下面第 2 步的完整语料包。目前没有一键下载语料或通用资料导入界面；只想阅读代码或运行自动测试，可以跳过语料准备。

### 1. 获取代码并安装依赖

```powershell
git clone git@github.com:rebelll-che/mind-spark.git
cd mind-spark
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

上面的克隆地址需要已配置 GitHub SSH 认证；也可以使用 `https://github.com/rebelll-che/mind-spark.git`。`.[dev]` 同时安装应用、测试和打包依赖；不需要测试或打包时，最后一条命令改为 `.\.venv\Scripts\python.exe -m pip install -e .`。

### 2. 准备本地语料

源码运行需要当前分支配套的预构建语料包。下列结构默认位于项目根目录，也可以通过环境变量 `MINDSPARK_CORPUS_PACKAGE` 指向其他位置。

```text
corpus-package/
├─ index.db     # 预构建的 SQLite 检索索引
├─ originals/   # 原始材料
└─ works/       # 整理后的 Markdown
```

v0.2.0 开发分支使用选定的 88 份材料，范围见[当前版本入口](docs/versions/current/README.md)。维护者已有本地选材清单与源文件时，可运行 `.\.venv\Scripts\python.exe tools/build_local_corpus.py` 生成语料包，再将 `MINDSPARK_CORPUS_PACKAGE` 设为命令输出的 `LOCAL_PACKAGE` 路径。该命令使用本地已整理材料，需要先准备清单和源文件。v0.1.0 的运行方式见对应发布标签。

### 3. 启动并设置模型

```powershell
.\.venv\Scripts\python.exe -m mind_spark.main
```

打开“模型设置”：

1. API 格式选择 **OpenAI 兼容**；Anthropic 兼容格式尚未实现。
2. 默认 API 地址为 `https://api.deepseek.com`，填入该服务的 API Key。当前代码将模型固定为 **`deepseek-flash`**，还不能任意切换模型。
3. 勾选“启用在线模型连接”并保存。连接测试可选，不是开始对话的前置要求。

新建会话即可提问，例如：“请通俗解释异化劳动。”可以继续追问“劳动活动本身为什么会异化？”，并展开回答下方的材料依据。

在线问答会把所需的会话内容与材料摘录发送到配置的服务，并产生 API 费用；这不是完全离线的应用。会话、日志及非密钥配置保存在 Windows 当前用户的本地应用数据目录 `MindSpark/` 下；API Key 单独保存在 Windows 凭据管理器，按完整 API 地址区分，不写入项目源码或 `settings.json`。

## 开发、材料维护与打包

运行离线自动测试（使用临时样本，不需要真实语料或 API Key）：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

维护者可以转换来源文件，生成待检查的 Markdown 草稿：

```powershell
.\.venv\Scripts\mind-spark-corpus.exe convert "<来源文件>" "<尚不存在的输出.md>"
```

支持 Markdown、纯文本、HTML、EPUB、FB2、DOCX 和文本型 PDF；扫描件需要先做 OCR。转换结果不是已准入语料，仍需补齐来源信息并核对内容。普通应用用户不需要执行转换命令。

已有完整语料包时，在仓库根目录构建本地 Windows 程序包：

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm MindSpark.spec
```

输出为 **`dist/MindSpark/` 整个文件夹**，入口是其中的 `MindSpark.exe`。复制或移动程序时必须保留整个文件夹，不能只拿走 EXE，也不要从 `build/` 启动。

当前打包配置会带入所选语料包中的全部文件，仅用于已准备语料的本地个人构建。公开分发前仍需确认语料授权，不能直接把现有本地包上传为公开发行版。“无 Python、无旧应用数据的全新 Windows 环境”尚未纳入本版本实机验收。

## 当前结构

```text
mind-spark/
├─ README.md              # 项目介绍和运行入口
├─ AGENTS.md              # 项目协作与管理规则
├─ pyproject.toml         # 依赖、命令与测试配置
├─ MindSpark.spec         # Windows 打包配置
├─ src/mind_spark/        # 产品代码、图标和分词资源
├─ tests/                 # 自动测试
├─ docs/                  # 产品、技术、面试、复盘与版本文档
│  └─ versions/v0.1.0/    # 已验收版本的设计、实现、验收及重要变更
├─ corpus-package/       # 本地语料，不进入 Git
├─ corpus-collection/    # 新材料的收集与核对，不进入 Git 或程序包
└─ dist/                 # 本地生成的程序包，不进入 Git
```

`.venv/`、构建与测试缓存、`.tmp/`、`dist/`、`corpus-package/` 和 `corpus-collection/` 已由 `.gitignore` 排除。不要把 API Key、个人会话数据库或原始调试日志添加进仓库。部分验收文档引用本机保存的证据文件，这些文件不随源码分发。

## 文档导航

- [产品定位与演进](docs/product.md)：希望解决什么问题，以及长期方向。
- [当前技术结构](docs/architecture.md)：Agent、上下文、检索、依据和 Trace 怎样配合。
- [技术与开发规范](docs/engineering.md)：材料来源核实、转换、复核和记录的长期工作方法。
- [项目讲解与面试准备](docs/interview-guide.md)：产品、AI Coding 方法、工程选择和典型问题。
- [v0.1.0 版本归档](docs/versions/v0.1.0/README.md)：设计、实现、验收结果与已接受的限制。
- [阶段总结与复盘](docs/retrospectives.md)：已做能力、关键问题和后续改进。
- [项目协作规则](AGENTS.md)与[管理方法变更](docs/management-log.md)：项目怎样推进、审查与记录。

## 许可状态

项目尚未选定并添加根目录许可证，不应把上游组件的许可视为整个项目的许可。随源码保留的 [DeepSeek 分词资源许可证](src/mind_spark/llm/deepseek_v41/LICENSE) 适用于对应上游资源；作品全文及原始文件不包含在 Git 仓库中；完整原著Skill在本地生成，见上文。

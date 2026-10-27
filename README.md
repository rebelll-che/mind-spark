# Mind Spark

与思想对话，让新的想法产生火花。

Mind Spark 是一个基于思想家原始材料的对话应用：帮助初次接触的人理解一种思想，也让已有了解的人通过追问、讨论和质疑深入交流。它希望呈现材料中的思想，而不是冒充历史人物本人。

> 当前版本：`v0.1.0`，Windows 桌面内部原型，已于 2026-10-26 通过用户最终验收。版本文档已归档，源码发布以同名 Git 标签为准；本地含完整语料的程序包不公开上传。范围与限制见[版本入口](docs/versions/v0.1.0/README.md)。

## 当前能做什么

- 围绕马克思的九部中文作品进行多轮问答，也能进行一般交流；第一版只有这一位人物和这一套固定材料。
- Agent 根据问题与已有对话决定是否搜索本地材料，需要时继续查找，再组织回答；没有联网搜索。
- 回答下方可展开依据卡片，查看关联的材料片段、作品和位置，并继续阅读原文上下文。
- 保存历史会话、回答依据和运行记录；支持长上下文压缩、取消和重试。开发者可查看每次模型请求、响应及工具执行的 Trace。

技术上使用 **Python + PySide6** 构建桌面界面，**SQLite + jieba + FTS5/BM25** 完成本地中文检索，以 **ReAct 循环**组织模型和工具调用。运行时不依赖 LangChain 或 LangGraph。详细机制见[技术结构](docs/architecture.md)。

## 快速开始（Windows 源码运行）

需要 Git、**Python 3.12.x** 和可用的在线模型 API Key；以下命令在 PowerShell 中执行。当前已有实机验证针对 Windows 11，不宣称其他系统已经适配。

**先了解一个限制：仓库不包含九部作品全文及其原始文件。** 新环境只有源码和 API Key 仍不能启动主界面，还需要下面第 2 步的完整语料包。目前没有一键下载语料或通用资料导入界面；只想阅读代码或运行自动测试，可以跳过语料准备。

### 1. 获取代码并安装依赖

```powershell
git clone git@github.com:rebelll-che/mind-spark.git
cd mind-spark
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

上面的克隆地址需要已配置 GitHub SSH 认证；也可以使用 `https://github.com/rebelll-che/mind-spark.git`。`.[dev]` 同时安装应用、测试和打包依赖；不需要测试或打包时，最后一条命令改为 `.\.venv\Scripts\python.exe -m pip install -e .`。

### 2. 准备本地语料

合法取得并核对首版规定的九部作品，按项目格式整理后放入仓库根目录：

```text
corpus-package/
├─ originals/   # 原始文件，文件名使用文件内容的 SHA-256
└─ works/       # 每部作品一份带来源信息的 Markdown
```

作品范围与选定版本见[设计文档第 4.2 节](docs/versions/v0.1.0/design.md#42-首版封闭语料包)；文件头、来源关联和检查要求见[实现方案第 5 节](docs/versions/v0.1.0/implementation.md#5-材料怎样进入知识库)。当前程序要求完整的九部作品，不能用任意几篇 Markdown 代替。程序检查文件和索引的一致性，不代替对来源、全文完整性及分发权限的确认。

启动时应用会自动检查并安装这套语料、生成 SQLite 索引，不要求用户手动建库。如果当前 Windows 用户已经安装过完整有效语料，源码启动可以直接复用；新环境缺少有效语料则会停止启动并显示错误。

### 3. 启动并设置模型

```powershell
.\.venv\Scripts\python.exe -m mind_spark.main
```

打开“模型设置”：

1. API 格式选择 **OpenAI 兼容**；Anthropic 兼容格式尚未实现。
2. 默认 API 地址为 `https://api.deepseek.com`，填入该服务的 API Key。当前代码将模型固定为 **`deepseek-flash`**，还不能任意切换模型。
3. 勾选“启用在线模型连接”并保存。连接测试可选，不是开始对话的前置要求。

新建会话即可提问，例如：“请通俗解释异化劳动。”可以继续追问“劳动活动本身为什么会异化？”，并展开回答下方的材料依据。

在线问答会把所需的会话内容与材料摘录发送到配置的服务，并产生 API 费用；这不是完全离线的应用。会话、语料、日志及非密钥配置保存在 Windows 当前用户的本地应用数据目录 `MindSpark/` 下；API Key 单独保存在 Windows 凭据管理器，按完整 API 地址区分，不写入项目源码或 `settings.json`。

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

当前打包配置会带入 `corpus-package/` 中的全部文件，仅用于已准备语料的本地个人构建。公开分发前仍需确认语料授权，不能直接把现有本地包上传为公开发行版。“无 Python、无旧应用数据的全新 Windows 环境”尚未纳入本版本实机验收。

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

项目尚未选定并添加根目录许可证，不应把上游组件的许可视为整个项目的许可。随源码保留的 [DeepSeek 分词资源许可证](src/mind_spark/llm/deepseek_v41/LICENSE) 适用于对应上游资源；九部作品全文及原始文件不包含在 Git 仓库中。

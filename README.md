# Mind Spark

与思想对话，让新的想法产生火花。

Mind Spark 是一个基于思想家原始材料的对话应用：帮助初次接触的人理解一种思想，也让已有了解的人通过追问、讨论和质疑深入交流。它希望呈现材料中的思想，而不是冒充历史人物本人。

> 当前版本为已验收的Windows桌面内部原型 **v0.2.0**，历史文档和代码以同名Git标签为准（如`git show v0.2.0:docs/versions/v0.2.0/acceptance.md`）。应用安装包不上传Git；外置原著Skill独立维护，见下文。

当前源码为开发中的[v0.3.0](docs/versions/current/README.md)，包含134份马恩及列宁材料、共用表达指南和动态思想体系简介，尚未发布。下文运行说明对应当前源码。

## 当前能做什么

- 选择当前可用的“马克思主义”进行多轮问答，也支持一般交流；当前候选材料为134份马恩、列宁及相关合著选文，原著以纯文字使用。
- 会话按思想体系收纳并可折叠，启动和新建时显示欢迎页；旧会话保留历史内容，后续按体系身份继续。
- Agent 根据问题与已有对话决定是否搜索本地材料，需要时继续查找，再组织回答；没有联网搜索。
- 回答用可点击角标关联原文，下方按材料去重展示依据卡片，查看作品和章节出处。
- 保存历史会话、回答依据和运行记录；支持长上下文压缩、取消和重试。开发者可查看每次模型请求、响应及工具执行的 Trace。

技术上使用 **Python + PySide6** 构建桌面界面，**SQLite + jieba + FTS5/BM25** 完成本地中文检索，由 **LangGraph** 组织模型和工具调用。先检索小块，再返回相关原文，详细机制见[当前实现方案](docs/versions/current/implementation.md)。

## 对外原著 Skill

原著、阅读指引和对外Skill已独立维护在[marxism-skill](https://github.com/rebelll-che/marxism-skill)。外部Agent将该仓库内的`marxism-skill/`子目录作为完整Skill安装，使用自己的文件工具阅读原著，不需要启动Mind Spark或使用应用的索引。

Mind Spark在构建时导入选定的原著版本，安装包包含所需本地知识库；外置Skill可以独立安装使用。

## 快速开始（Windows 源码运行）

需要 Git、**Python 3.12.x** 和可用的在线模型 API Key；以下命令在 PowerShell 中执行，Python 命令均在已激活的 conda 环境 `mind-spark` 中运行。当前实机验证环境为 Windows 11。

作品全文在独立的原著Skill仓库维护。源码启动前按第2步取得配套材料并生成本地语料包；只阅读代码或运行离线自动测试，可以跳过语料准备。打包应用已随包带有知识库，普通用户不需要执行这些维护命令。

### 1. 获取代码并安装依赖

```powershell
git clone git@github.com:rebelll-che/mind-spark.git
cd mind-spark
conda create -n mind-spark python=3.12
conda activate mind-spark
python -m pip install -e ".[dev]"
```

上面的克隆地址需要已配置 GitHub SSH 认证；也可以使用 `https://github.com/rebelll-che/mind-spark.git`。`.[dev]` 同时安装应用、测试和打包依赖；不需要测试或打包时，最后一条命令改为 `python -m pip install -e .`。

### 2. 准备本地语料

将原著仓库放在应用仓库的同级目录，并检出应用`pyproject.toml`指定的固定提交。v0.3.0使用GitHub上已推送的Skill来源，构建工具会读取其中的正式`marxism-skill/`子目录。已发布的v0.2.0按其标签使用配套来源。

```powershell
git clone https://github.com/rebelll-che/marxism-skill.git ..\marxism-skill
$skillRevision = python -c "import pathlib,tomllib; print(tomllib.loads(pathlib.Path('pyproject.toml').read_text(encoding='utf-8'))['tool']['mind-spark']['corpus']['revision'])"
git -C ..\marxism-skill checkout $skillRevision
python tools/build_local_corpus.py
```

构建使用当前134份选文和配套表达指南、体系简介，不依赖历史下载缓存或私人的收集清单。命令打印`LOCAL_PACKAGE`和生成路径；将下面的值替换为实际输出路径：

```powershell
$env:MINDSPARK_CORPUS_PACKAGE = '<LOCAL_PACKAGE输出的完整路径>'
```

生成包包含`index.db`、`works/`、`guides/`指导文件及`originals/`中的Markdown编译输入快照。当前无图片依赖。环境变量用于本次源码启动或PyInstaller打包；项目根目录`corpus-package/`只有来源与当前指定提交一致且包含配套`guides/`时才可直接使用，旧版包须更换。工具只生成新包，不覆盖已安装语料或会话。材料升级、验证和交付见[工程规范](docs/engineering.md)。

### 3. 启动并设置模型

```powershell
python -m mind_spark.main
```

打开“模型设置”：

1. API 格式选择 **OpenAI 兼容**；Anthropic 兼容格式尚未实现。
2. 默认 API 地址为 `https://api.deepseek.com`，填入该服务的 API Key。当前代码将模型固定为 **`deepseek-flash`**，还不能任意切换模型。
3. 勾选“启用在线模型连接”并保存。连接测试可选，不是开始对话的前置要求。

新建会话即可提问，例如：“请通俗解释异化劳动。”可以继续追问“劳动活动本身为什么会异化？”，并展开回答下方的材料依据。

在线问答会把所需的会话内容与材料摘录发送到配置的服务，并产生 API 费用；这不是完全离线的应用。会话、日志及非密钥配置保存在 Windows 当前用户的本地应用数据目录 `MindSpark/` 下；API Key 单独保存在 Windows 凭据管理器，按完整 API 地址区分，不写入项目源码或 `settings.json`。

## 使用本地程序包

本地构建的程序位于`dist/MindSpark/`，打开其中的`MindSpark.exe`即可。复制程序时携带整个文件夹，包括其中的依赖和知识库；`build/`是构建中间产物，不是程序入口。

从源码运行见上面的步骤。开发、测试和打包见[协作规则](AGENTS.md)及[工程规范](docs/engineering.md)。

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
│  └─ versions/current/  # 当前版本文档，历史版本从 Git 标签读取
├─ corpus-package/       # 本地语料，不进入 Git
└─ dist/                 # 本地生成的程序包，不进入 Git
```

## 文档导航

- [产品定位与演进](docs/product.md)：希望解决什么问题，以及长期方向。
- [当前技术结构](docs/architecture.md)：Agent、上下文、检索、依据和 Trace 怎样配合。
- [技术说明](docs/engineering.md)：材料导入、验证和本地构建。
- [项目讲解与面试准备](docs/interview-guide.md)：产品、AI Coding 方法、工程选择和典型问题。
- [当前开发版本](docs/versions/current/README.md)：v0.3.0目标与进展。
- [开发日志](docs/development-log.md)：跨版本累计的重要变更、原因和结果；v0.1.0、v0.2.0的设计、实现和验收文档从同名Git标签读取。
- [阶段总结与复盘](docs/retrospectives.md)：已做能力、关键问题和后续改进。
- [开发协作](AGENTS.md)：开发和维护入口。

## 许可状态

项目尚未选定并添加根目录许可证，不应把上游组件的许可视为整个项目的许可。随源码保留的 [DeepSeek 分词资源许可证](src/mind_spark/llm/deepseek_v41/LICENSE) 适用于对应上游资源；作品全文在独立的原著仓库维护，见上文；其来源和许可说明以材料仓库为准。

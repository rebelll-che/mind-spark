# Mind Spark

与思想对话，让新的想法产生火花。

Mind Spark 是一个基于思想家原始文献的对话应用：帮助初次接触的人理解一种思想，也让已有了解的人通过追问、讨论和质疑深入交流。它呈现材料中的思想，而不是冒充历史人物本人。

> 本页对应 Windows 桌面发布版 **v0.4.0**。已发布历史版本按同名 Git 标签查阅，安装包见 [GitHub Releases](https://github.com/rebelll-che/mind-spark/releases)。原著与外置 Skill 独立维护。

v0.4.0 将模型设置、原著依据和运行诊断整合进同一主窗口，采用桌面客户端加本机后台服务结构，并提供 Windows 安装包。上一版变更见 [v0.3.0 标签](https://github.com/rebelll-che/mind-spark/tree/v0.3.0)。

## 当前能做什么

- 选择“马克思主义”进行多轮问答，也支持日常交流。本地知识库收录 134 份马克思、恩格斯、列宁及相关合著选文。
- 会话按思想体系分组折叠，启动和新建时显示欢迎页；历史会话保留原有记录，后续对话沿用体系身份。
- Agent 根据问题与上文决定是否检索本地材料，需要时继续补查，再组织回答；不联网搜索。
- 点击回答中的数字角标或底部原文按钮，即可在右侧打开本条回答的原著依据，核对出处与完整原文片段。
- 本地保存历史会话、回答依据和运行记录，支持长对话自动摘要压缩、停止生成和按轮重试；开启开发者模式可查看每次模型请求、响应和工具调用的 Trace。

PySide6 桌面端自动启动同机后台服务，通过本地接口读写会话并接收问答进度；后台基于本地全文索引检索原著，由 Agent 循环组织查找与作答。详见[技术结构](docs/architecture.md)。

## 对外原著 Skill

原著、阅读指引和对外 Skill 独立维护在 [marxism-skill](https://github.com/rebelll-che/marxism-skill)。外部 Agent 可直接安装该仓库内的 `marxism-skill/` 子目录阅读原著，不需要运行 Mind Spark。Mind Spark 在构建时导入固定提交的原著快照，安装包已自带本地知识库。

## Windows 安装与卸载

从 [GitHub Releases](https://github.com/rebelll-che/mind-spark/releases) 下载 `MindSpark-0.4.0-win-x64-setup.exe`，在 Windows 11 x64 双击安装后从开始菜单或桌面快捷方式打开。安装包已包含运行环境和知识库；在线问答前，在应用内「模型设置」填写服务地址和 API Key 即可。

退出应用后，从 Windows「设置 → 应用 → 已安装的应用」卸载。卸载会移除程序与快捷方式，并可选择保留或一并删除本机会话、设置和 API Key。

## 开发者从源码运行

需要 Git、**Python 3.12.x** 和可用的在线模型 API Key。以下命令在 PowerShell 的 `mind-spark` conda 环境中执行（只看代码或运行离线测试可跳过第 2 步语料构建）。

### 1. 获取代码并安装依赖

```powershell
git clone git@github.com:rebelll-che/mind-spark.git
cd mind-spark
conda create -n mind-spark python=3.12
conda activate mind-spark
python -m pip install -e ".[dev]"
```

未配置 SSH 时可改用 `https://github.com/rebelll-che/mind-spark.git`。不需要测试和打包依赖时，最后一条命令可改为 `python -m pip install -e .`。

### 2. 准备本地语料

将原著仓库克隆到应用同级目录，检出 `pyproject.toml` 指定的固定提交后构建本地语料包：

```powershell
git clone https://github.com/rebelll-che/marxism-skill.git ..\marxism-skill
$skillRevision = python -c "import pathlib,tomllib; print(tomllib.loads(pathlib.Path('pyproject.toml').read_text(encoding='utf-8'))['tool']['mind-spark']['corpus']['revision'])"
git -C ..\marxism-skill checkout $skillRevision
python tools/build_local_corpus.py
```

将命令输出的 `LOCAL_PACKAGE` 路径设为当前会话环境变量：

```powershell
$env:MINDSPARK_CORPUS_PACKAGE = '<LOCAL_PACKAGE输出的完整路径>'
```

若项目根目录已有旧版 `corpus-package/` 且与当前固定提交不一致，须按上式重新生成。语料包结构、导入与核验规则见[工程规范](docs/engineering.md)。

### 3. 启动并设置模型

```powershell
python -m mind_spark.main
```

打开左下角「模型设置」，填写兼容 OpenAI `/models` 与 DeepSeek 对话协议的 HTTPS 地址及 API Key，点击「发现模型」选择默认模型与推理强度，开启连接后保存。回到欢迎页即可提问或点选示例问题，并在右侧打开原著依据核对出处。

在线问答会将必要的对话上下文与检索片段发给所选模型服务并可能产生费用。会话、设置和日志保存在当前 Windows 用户的本地应用数据目录 `MindSpark/`，API Key 按服务地址保存在 Windows 凭据管理器。

## 开发者构建

PyInstaller 将桌面端、后台服务和知识库打入同一目录，Inno Setup 从该目录生成安装包。构建命令、语料导入与测试规范见[工程规范](docs/engineering.md)，协作规则见[协作规则](AGENTS.md)。

## 目录结构

```text
mind-spark/
├─ README.md              # 项目介绍与快速上手
├─ AGENTS.md              # 协作与管理规则
├─ pyproject.toml         # 依赖、语料版本与测试配置
├─ MindSpark.spec         # Windows 双入口打包配置
├─ installer/             # Inno Setup 安装脚本
├─ tools/                 # 语料构建与 Windows 打包脚本
├─ src/mind_spark/        # 桌面端、后台服务、Agent 与检索代码
├─ tests/                 # 单元与集成测试
├─ docs/                  # 产品定位、技术结构、工程规范与前端原型稿
├─ corpus-package/        # 本地生成的语料包（不入 Git）
└─ dist/                  # 本地构建产物（不入 Git）
```

## 文档导航

- [产品定位与演进](docs/product.md)：要解决的问题、边界原则与长期方向。
- [当前技术结构](docs/architecture.md)：前后端分工、Agent 循环、上下文、检索与 Trace。
- [工程规范](docs/engineering.md)：语料导入、离线测试、Windows 打包与环境恢复。
- [前端视觉与交互原型稿](docs/frontend-prototype.html)：桌面端视觉与交互设计参考（浏览器打开即可预览）。
- [协作与管理规则](AGENTS.md)：开发流程、文档体系与 Git 规范。

## 许可状态

项目根目录尚未选定开源许可证，上游组件许可不等同于整仓许可。随源码保留的 [DeepSeek 分词资源许可证](src/mind_spark/llm/deepseek_v41/LICENSE) 仅适用于对应分词文件；原著来源与许可说明以 `marxism-skill` 仓库为准。

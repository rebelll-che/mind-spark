# Mind Spark

> 当前状态：首个产品版本 `v0.1.0` 正在验收，详细进度以[当前版本入口](docs/versions/current/README.md)为准。

Mind Spark 基于人物公开或已授权的书籍、文章、访谈等资料，构建有证据、可追溯、能够呈现观点演变的人物思想模型。

## 文档导航

- [产品定位与演进](docs/product.md)：保存当前有效的产品定位、问题定义、产品原则、长期路线和跨版本成功标准。
- [当前技术结构](docs/architecture.md)：说明系统目前怎样组织 Agent、上下文、工具、会话恢复、Trace、语料搜索和证据。
- [项目讲解与面试准备](docs/interview-guide.md)：从产品愿景、AI Coding 方法、工程实现、关键问题和验证结果五个角度讲解项目，并链接到各项事实的标准来源。
- [当前版本](docs/versions/current/README.md)：`v0.1.0` 的目标、状态和版本文档入口。
- [项目协作与管理规则](AGENTS.md)：任务分级、设计、实现、验收、复盘、文档和版本管理规则。
- [项目管理方法变更记录](docs/management-log.md)：说明重要管理方法为什么调整、想解决什么、实际改了什么以及结果怎样。

## 当前可运行内容

本机项目目录为 `D:\mind-spark`，程序位于 `dist/MindSpark/MindSpark.exe`，数据保存在 Windows 当前用户的本地应用数据目录下的 `MindSpark`。开发环境已按原依赖版本重建，命令和项目导入均使用新路径。请从文件资源管理器打开程序；受 Windows 重定向影响的启动方式会明确停止，不再创建另一套空数据。数据恢复、程序包及人工验证结果，以及尚待完成的 Codex 会话交接，见[当前版本入口](docs/versions/current/README.md)。

当前代码已经形成可运行的桌面应用候选，本机也已部署通过检查的正式语料；输入可用的 API Key 后才能进行真实材料问答。应用尚未通过完整产品验收。使用 Python 3.12 在 PowerShell 中运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m mind_spark.main
```

运行现有测试：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

维护者可以把一份来源文件转换成待人工检查的 Markdown 草稿：

```powershell
.\.venv\Scripts\mind-spark-corpus.exe convert <来源文件> <输出.md>
```

检查完成并按批准格式组成完整语料包后，可以校验九部必需作品并生成本地索引：

```powershell
.\.venv\Scripts\mind-spark-corpus.exe prepare <语料包目录>
```

九部真实作品不会进入 Git 跟踪或未来未经授权的公开发布包；当前本地个人验收包会携带本机已经准入的固定语料，并在首次启动时自动安装。以上命令只供项目维护者转换、检查或排查语料，普通用户不需要运行。

## 当前结构

```text
mind-spark/
├─ README.md               # 项目入口和当前状态
├─ AGENTS.md               # 当前有效的项目协作与管理规则
├─ pyproject.toml          # Python 项目、依赖和测试配置
├─ src/mind_spark/         # 当前产品代码
├─ tests/                  # 自动测试
└─ docs/
   ├─ product.md           # 产品定位、原则和跨版本演进路线
   ├─ architecture.md      # 当前实际系统的跨版本技术结构
   ├─ interview-guide.md   # 项目讲解、面试问答和原始证据索引
   ├─ project-decisions.md # 跨版本的重要产品决定
   ├─ management-log.md    # 项目管理方法的重要变更
   └─ versions/
      └─ current/
         ├─ README.md          # 当前版本入口与状态
         ├─ design.md          # 当前产品设计及审议状态
         ├─ implementation.md  # 当前技术方案及审议状态
         ├─ acceptance.md      # 当前验收标准及审议状态
         ├─ development-log.md # 当前版本的重要变更
         └─ assets/            # 已审视觉方向稿
```

工程规范、经验和复盘文件继续按 `AGENTS.md` 规定的触发条件创建，不提前建立空文档。

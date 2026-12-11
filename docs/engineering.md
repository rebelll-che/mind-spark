# 项目技术与开发规范

本文件说明 Mind Spark 跨版本遵守的语料导入、测试、打包与环境恢复方法。当前程序结构见 [architecture.md](architecture.md)，产品定位见 [product.md](product.md)。

## 1. 原著维护与双仓边界

原著、导读和外置 Skill 统一在同级独立仓库 [marxism-skill](https://github.com/rebelll-che/marxism-skill) 维护（正式内容位于 `marxism-skill/` 子目录，作品存放在 `references/works/`）。材料的收集、选材与校对按 Skill 仓库 `AGENTS.md` 执行；本仓库只负责按固定提交导入、建立检索索引和打包交付，不反向维护第二套原著，也不在运行时联网拉取材料。

## 2. 从固定快照构建知识库

`pyproject.toml` 的 `[tool.mind-spark.corpus]` 记录了材料仓库与固定 Git 提交。将同级 `marxism-skill` 检出到该提交且确认无未提交修改后，在应用根目录运行：

```powershell
python tools/build_local_corpus.py
```

工具核对 Git HEAD 后，从正式子目录读取选定作品及两份指南（`references/expression-guide.md` 与 `references/overview.md`），在独立输出目录生成 `originals/`、`works/`、`guides/`、`index.db` 与 `manifest.json`，并在完成离线检索自检后打印 `LOCAL_PACKAGE` 路径（不会覆盖已安装应用或用户会话数据）。需要测试特定提交时可通过 `--skill-directory` 与 `--source-revision` 显式指定。

## 3. Markdown 输入快照规则

- **原始输入留档：**每份 Skill 原著按原始字节保存为 `originals/<SHA256>.md`，用于核对构建输入，不代表早期下载的 PDF 原件。
- **元数据归一化：**生成的 `works/` 将头部 `source_file`、`source_sha256` 指向对应 `originals/` 快照；缺省时补 `text_status` 为“原著文本”、补 `checked_on` 为本次本地结构检查日期；原有作者、版本、出处及正文换行保持不变。
- **指南原样复制：**共用表达指南与体系简介原字节复制到 `guides/`，仅供组装系统提示词，不进入全文检索索引。

## 4. 验证与打包交付

- **材料核对：**更新语料提交时比较文件路径集合与字节哈希，不只看篇数；已完成的内容审查不因目录迁移重复执行收费问答。
- **离线回归：**在激活的 `mind-spark` 环境中运行 `python -X utf8 -m pytest -q`，全部使用临时目录和模拟模型，不发起真实网络请求，也不触碰日常用户数据。
- **实机验收：**最终人工体验使用正式 `dist/MindSpark/MindSpark.exe` 与统一用户数据目录（见 `AGENTS.md` 第 6.4 节）；源码转换辅助命令为 `mind-spark-corpus convert "<来源文件>" "<输出.md>"`。
- **Windows 打包：**在已激活的 Python 3.12 环境（且 `MINDSPARK_CORPUS_PACKAGE` 指向已核验语料包）中，用 `tools/build_windows.ps1` 构建前后端双入口目录，再用 Inno Setup 编译用户级安装包：

```powershell
python -X utf8 -m pytest -q
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\build_windows.ps1
ISCC.exe "/DPayloadDir=$((Get-Location).Path)\dist\MindSpark" "/O$((Get-Location).Path)\dist" installer/MindSpark.iss
```

桌面交互测试用现有的 `pytest-qt` 和 Qt Test 模拟点击、键盘输入和窗口使用场景。优先通过控件的名称、角色和可见内容定位，等待相关信号或可观察状态后核对结果。异步请求用隔离数据和可控制的响应覆盖成功、失败和延迟。比如点击引用后，应打开对应原文，返回聊天后仍能继续查看其他引用。[pytest-qt 信号等待](https://pytest-qt.readthedocs.io/en/latest/signals.html) · [Testing Library 测试原则](https://testing-library.com/docs/guiding-principles/)

窗口宽窄和缩放可作为场景输入，用于检查内容是否可达、阅读位置是否保留。配色、尺寸、间距、动效和控件排布由实机对照视觉稿核对。[Playwright 用户行为测试](https://playwright.dev/docs/best-practices#test-user-visible-behavior)

## 5. 工作区迁移与资料位置

迁移工作区时保留仓库 `.git` 与双仓相对目录关系，不复制 `.venv/`、`build/`、`.tmp/`、`.pytest-tmp/`、`.pytest_cache/` 和 `__pycache__/`。本机 `AppData` 会话与系统凭据不跨机复制。

| 内容 | 保存位置 |
| --- | --- |
| 原著唯一来源 | 同级仓库 `marxism-skill/references/works/` |
| 前端视觉原型 | `docs/frontend-prototype.html` |
| 私有进度与研发过程文档 | 同级私有仓库 `private-docs/`（如有） |
| 验收原始证据 | `artifacts/acceptance/<版本>/`（不入 Git） |
| 可重建临时产物 | `.tmp/`（用完核对后清理） |

## 6. 迁移后的环境恢复

### 6.1 核对 Git 状态

```powershell
git status --short --branch
git rev-parse HEAD
git remote -v
```

确认分支、提交和未提交改动与迁移前一致。注意 `ssh -T git@github.com` 认证成功时退出码通常也为 `1`，以输出中的账号提示为准；密码、Token 和私钥严禁写入对话或仓库文件。

### 6.2 恢复 Python 3.12 环境

项目要求 **Python 3.12.x**（`pyproject.toml` 限定 `>=3.12,<3.13`）。同机优先复用现有 `mind-spark` 环境，换机按以下步骤重建：

```powershell
conda create -n mind-spark python=3.12
conda activate mind-spark
python -m pip install -e ".[dev]"
python -m pip check
python -c "import mind_spark, PySide6, fastapi, uvicorn, langgraph, openai; print('OK')"
```

部分桌面 Agent 沙箱会将子进程对 `AppData\Local` 的访问重定向到自身包目录，触发 `MindSpark.exe` 的数据路径保护并拒绝启动；遇到该提示时，改用 `explorer.exe "<MindSpark.exe完整路径>"` 交由系统资源管理器启动即可正常进入。

### 6.3 核对语料包并从源码启动

若现有 `corpus-package/` 的 `manifest.json` 来源提交、作品集合及 `guides/` 与当前 `pyproject.toml` 一致，可直接复用；缺失或不一致时按第 2 节重建。设置语料包路径后即可从源码启动桌面端：

```powershell
$env:MINDSPARK_CORPUS_PACKAGE = '<LOCAL_PACKAGE输出的完整路径>'
python -m mind_spark.main
```

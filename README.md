# 数匿云 · 文档隐私外发自查

面向文档外发场景的本地隐私识别、上下文风险评级与脱敏工具。支持 DOCX、PDF、PNG、JPG/JPEG 文档，以及 XLSX、CSV、TXT、JSON、MySQL 字段级 FF3-1、AES-128、SM4、加盐 SHA-256 和 Mask 脱敏。

文档审查、批量处理和数据脱敏功能页共用本地黑白名单词库。右上角“更多 → 黑白名单词库”支持增删与预览，黑名单 TXT 批量导入，JSON 导出及恢复；服务会自动从 `data/lexicon.json` 载入配置。白名单优先豁免，黑名单词条强制脱敏。页面样式和图标使用项目内固定版本，不依赖 CDN；文档解析及脱敏在本地服务完成。

批量处理页分为独立的“批量文档审查”和“批量数据脱敏”视图，切换时各自保留文件选择、进度和结果。文档审查支持同时上传最多 20 份 DOCX/PDF/PNG/JPG，单份不超过 25 MB；数据脱敏支持 XLSX/CSV/TXT/JSON，每份可选择 FF3-1、AES-128、SM4、加盐 SHA-256 或 Mask 一键算法，JSON 单份不超过 20 MB。每批总量不超过 100 MB。逐份显示进度及结果，可单独下载或将成功的结果打包导出为 ZIP；失败文件不会阻断其他文件。数据任务可进入对比详情与密钥管理页。

## Windows 桌面版

本机的 Windows x64 便携版位于 `D:\data.protect.windows\dist`。打开其中的 `ShuNiYun-Desktop` 文件夹，双击 `数匿云.exe` 即可启动。分发时使用同一发布目录里的 `数匿云-Windows-x64.zip`，在目标机器上完整解压后运行。应用内置 Python、OCR/NER 模型和本地处理服务。

桌面版提供独立窗口、模型加载页、系统文件选择、下载另存为和退出时服务清理。同一用户数据目录只运行一个窗口，避免重复加载模型。私有数据保存在 `%LOCALAPPDATA%\ShuNiYun`，不会写入程序安装目录，也不会迁移或附带项目已有的业务数据和密钥。

运行要求、数据备份、源码启动与可复现打包步骤见 [桌面版使用说明](docs/桌面版使用说明.md)。

## 网页版启动

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-ai.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000>。

安装完成后也可使用后台启动脚本，关闭 PowerShell 后服务仍会继续运行：

```powershell
.\start-server.ps1
```

基础依赖支持 DOCX 原生文本、PDF 原生文本、图片坐标打码。若需要扫描 PDF / 图片 OCR 和中文模型 NER，请在 Python 3.10-3.12 环境安装：

```powershell
python -m pip install -r requirements-ai.txt
```

NER 模型可通过环境变量 `NER_MODEL` 配置，默认使用 `shibing624/bert4ner-base-chinese`。下载后的 OCR/NER 模型保存在 `data/models`。AI 依赖或模型未就绪时，系统会自动降级为结构化正则与提示词规则，并在界面显示当前能力。

部署后可运行完整自检：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -m scripts.verify_ai
```

## 接口

- `POST /api/v1/files`：上传并处理文件
- `GET /api/v1/jobs/{job_id}`：查询分析结果
- `GET /api/v1/jobs/{job_id}/download?kind=masked|report`：下载脱敏文件或报告
- `POST /api/v1/batches`：用重复的 `files` 表单字段上传多份文档，异步建立批量任务
- `POST /api/v1/structured/batches`：重复的 `files` 与逐文件对应的 `algorithms` 表单字段，建立多份数据脱敏任务
- `GET /api/v1/batches/{batch_id}`：查询逐文件状态与处理进度
- `GET /api/v1/batches/{batch_id}/download`：下载成功文件的脱敏版本及报告 ZIP
- `GET /api/v1/capabilities`：查询当前运行环境能力
- `POST /api/v1/structured/files`：上传 XLSX/CSV/TXT/JSON 并建立字段任务
- `POST /api/v1/structured/mysql`：连接 MySQL 表并建立字段任务
- `GET /api/v1/lexicon`：读取词库；`POST` / `DELETE /api/v1/lexicon/{whitelist|blacklist}`：增删词条
- `POST /api/v1/lexicon/blacklist/import`：导入 UTF-8 TXT；`GET /api/v1/lexicon/export` 与 `PUT /api/v1/lexicon`：备份及恢复 JSON
- `POST /api/v1/structured/tasks/{task_id}/execute`：异步执行字段级脱敏规则
- `POST /api/v1/structured/decrypt`：解密 AES-128/SM4 GCM 字段值
- `GET /api/v1/structured/tasks/{task_id}/download`：下载结构化脱敏结果

上传文件与结果默认保存在 `data/jobs`，服务不会向外部发送文档内容。

字段算法、接口、配置和密钥轮换说明见 [docs/FF3-1.md](docs/FF3-1.md)。

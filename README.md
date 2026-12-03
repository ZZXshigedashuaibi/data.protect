# 数匿云・文档隐私外发自查

> 面向文档外发场景的本地隐私识别、上下文风险评级与脱敏工具

## ✨ 项目简介

数匿云是一套**本地运行、不上传原始文档**的隐私自查与脱敏工具，面向企业文档外发、数据交付场景。支持文档隐私风险识别、风险评级、字段级脱敏，所有解析、OCR、NER 识别、加密脱敏逻辑均在本地完成，原始数据不会外发至第三方服务。

支持文件类型：`DOCX`、`PDF`、`PNG`、`JPG/JPEG`、`XLSX`、`CSV`、`TXT`、`JSON`；同时支持直接对接 MySQL 数据表做字段脱敏。
内置脱敏算法：**FF3-1、AES-128、SM4、加盐 SHA-256、Mask 掩码脱敏**。

## 📌 核心特性

- 本地黑白名单词库，白名单优先豁免，黑名单词条强制脱敏；支持词条增删、TXT 批量导入、JSON 导出备份恢复
- 文档审查、批量数据脱敏相互隔离，各自保留任务进度、文件列表与结果
- 图片 / PDF OCR 识别、中文 NER 实体识别；AI 模型未就绪时自动降级为正则规则引擎
- 独立 Windows 便携桌面版，开箱即用，无需额外部署服务
- Web 服务接口化，可对接内部系统；支持异步批量任务、进度查询、打包导出
- 页面资源本地加载，无 CDN 依赖；失败任务不阻断同批次其他文件
- 支持 AES-128 / SM4 GCM 密文解密，配套密钥管理

## 📦 Windows 桌面版（推荐）

无需配置 Python 环境，一键启动：

1. 解压 `dist/数匿云-Windows-x64.zip`
2. 进入 `ShuNiYun-Desktop` 文件夹
3. 双击 `数匿云.exe` 启动，**保留目录内全部配套文件夹**

> 桌面版内置 Python 运行时、OCR/NER 模型与本地服务；单用户同一数据目录仅允许运行一个实例，避免重复加载模型。
> 用户私有数据存放路径：`%LOCALAPPDATA%\ShuNiYun`，不污染程序目录，不会附带项目内置业务密钥与样本数据。
> 详细打包、备份、运行说明：[桌面版使用说明](docs/%E6%A1%8C%E9%9D%A2%E7%89%88%E4%BD%BF%E7%94%A8%E8%AF%B4%E6%98%8E.md)

## 🚀 网页版部署（源码启动）
> Python 版本要求：3.10 ~ 3.12
# 创建虚拟环境
py -3.11 -m venv .venv
# 安装基础依赖
.\.venv\Scripts\python.exe -m pip install -r requirements-ai.txt
# 启动 uvicorn 服务
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
访问地址：`http://127.0.0.1:8000`

后台常驻启动脚本（关闭终端服务继续运行）

```
.\start-server.ps1
```

> 基础依赖仅支持 DOCX、PDF 原生文本解析与图片打码；OCR 图像识别、中文 NER 实体识别需要 `requirements-ai.txt`。

### 模型配置

NER 识别模型由环境变量 `NER_MODEL` 指定，默认：`shibing624/bert4ner-base-chinese`
模型下载缓存目录：`data/models`

### 自检命令

.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -m scripts.verify_ai
```

## 📡 API 接口文档

表格

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/api/v1/files` | POST | 上传单份文档并启动处理 |
| `/api/v1/jobs/{job_id}` | GET | 查询单文件任务分析结果 |
| `/api/v1/jobs/{job_id}/download?kind=masked\|report` | GET | 下载脱敏文件 / 风险报告 |
| `/api/v1/batches` | POST | 批量文档审查，异步创建批量任务 |
| `/api/v1/structured/batches` | POST | 结构化文件批量脱敏（支持指定每份文件算法） |
| `/api/v1/batches/{batch_id}` | GET | 查询批量任务进度与文件状态 |
| `/api/v1/batches/{batch_id}/download` | GET | 打包下载全部成功脱敏文件与报告 ZIP |
| `/api/v1/capabilities` | GET | 查询当前环境可用能力（OCR/NER/ 算法） |
| `/api/v1/structured/files` | POST | 上传结构化文件（XLSX/CSV/TXT/JSON）创建字段脱敏任务 |
| `/api/v1/structured/mysql` | POST | 连接 MySQL 数据表，创建字段脱敏任务 |
| `/api/v1/lexicon` | GET | 读取黑白名单词库 |
| `/api/v1/lexicon/{whitelist\|blacklist}` | POST / DELETE | 新增 / 删除词条 |
| `/api/v1/lexicon/blacklist/import` | POST | 批量导入 UTF-8 TXT 黑名单 |
| `/api/v1/lexicon/export` | GET | 导出词库 JSON 备份 |
| `/api/v1/lexicon` | PUT | 从 JSON 恢复词库 |
| `/api/v1/structured/tasks/{task_id}/execute` | POST | 异步执行字段脱敏规则 |
| `/api/v1/structured/decrypt` | POST | 解密 AES-128 / SM4 GCM 密文字段 |
| `/api/v1/structured/tasks/{task_id}/download` | GET | 下载结构化脱敏结果 |

> 上传文件与任务缓存默认存放：`data/jobs`，原始文档不会向外网传输。
> 算法细节、密钥轮换、加解密规范：[docs/FF3-1.md](docs/FF3-1.md)

## 📏 任务限制

- 文档审查：单次最多 20 份 DOCX/PDF/PNG/JPG，单文件上限 25MB
- 结构化脱敏：JSON 单文件上限 20MB
- 单批次总容量上限：100MB
- 词库配置自动加载路径：`data/lexicon.json`

## ⚠️ 安全说明

- 所有文档、数据表处理均在本地服务执行，**无自动上传外网逻辑**
- 白名单优先豁免匹配内容，黑名单命中内容强制脱敏
- AES/SM4 支持解密，密钥请妥善保管，建议单独密钥管理
- 桌面版退出时自动清理后台服务进程

## 📄 目录说明

```
├── app/                # FastAPI后端主程序
├── docs/               # 文档：桌面版说明、FF3-1算法规范
├── dist/               # 打包产物，存放Windows便携压缩包
├── data/
│   ├── jobs/           # 任务缓存、上传文件、输出结果
│   ├── models/         # OCR、NER模型缓存
│   └── lexicon.json    # 黑白名单词库
├── tests/              # 单元测试用例
├── scripts/            # 自检、辅助脚本
├── requirements-ai.txt # AI/OCR/NER完整依赖
├── start-server.ps1    # 后台常驻启动脚本
└── extra_config.yaml   # 可选扩展配置

更多技能

技能

快速

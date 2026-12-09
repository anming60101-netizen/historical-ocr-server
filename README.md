# 历史文献 OCR 云端服务（可执行版）

真正提供 HTTP API 的 Python 服务，适用扫描PDF及繁体竖排原始图像。**它不是五款上游产品的完整打包版**：当前可独立运行的引擎为 Tesseract 竖排中文，集成 OpenCV 栏序分析、页码审计及 Markdown/JSON/ZIP 输出；PaddleOCR 和 Kraken 是可选依赖，须实际安装并提供适用模型；CathayOCR Windows 发行包只能部署在 Windows 计算节点，其本地 Windows 功能无法直接在 Linux Docker 中调用。

## 本地或云端启动

```bash
# Docker（推荐）
docker build -t historical-ocr-api .
docker run -e OCR_API_KEY='<请用随机密钥替换>' -p 10000:10000 historical-ocr-api
```

如果已有 Tesseract 及依赖：

```bash
pip install -r requirements.txt
export OCR_API_KEY='请替换'
uvicorn app.main:app --host 0.0.0.0 --port 10000
```

## 实际 API

- `GET /health`：不公开凭证，公开健康检查。
- `GET /engines`：请求头 `X-OCR-API-Key`，返回真实引擎状态。
- `POST /jobs`：`multipart/form-data` 含 `file` PDF、`engine=tesseract`、`start`、`end` 和 `dpi`。
- `GET /jobs/{job_id}`：查询后台OCR进度。
- `GET /jobs/{job_id}/result.md`：直接下载逐页 Markdown。
- `GET /jobs/{job_id}/result.zip`：下载含 Markdown、逐栏坐标及模型来源的ZIP。

**所有 `/jobs` 接口必须附 `X-OCR-API-Key`。** 服务不会自动公开原始PDF，任何OCR文本均明确标记为待校，不能误称人工校订。

## 运行限制

Render 免费 Web Service 会休眠，文件存储非持久化；OCR后台任务可能在实例重启后丢失。长达215页的扫描本需要稳定的持久存储、任务队列、合适的内存和足额运行时长。`plan: free` 只供接口连通性和小样本验收测试，不能据此承诺持续批量处理。

当前 Dockerfile 实际安装的是 Tesseract（含繁体竖排模型），不是 PaddleOCR 或 Kraken 的完整可运行构建。若要加入它们，需在目标云端构建环境安装匹配版本、提供权重并检验图像识别；`requirements-paddle.txt` 和 `requirements-kraken.txt` 仅为可选依赖清单。

为了在 ChatGPT **网页端直接调用**，还需要在 Render 服务上增加并部署已验证的 MCP HTTPS 端点或受认证的 MCP 适配层，然后将实际端点写入私人插件的 `mcp.json` 并连接。此仓库当前只提供 HTTP REST API，尚未提供 MCP 服务。请勿把 `render.yaml` 存在或 Render 连接成功解释为部署完成。

第三方上游：https://github.com/PaddlePaddle/PaddleOCR · https://github.com/huutrungle2001/ChineseBookOCR · https://github.com/zzhjim02/CathayOCR · https://github.com/mittagessen/kraken · https://github.com/MH-API/chinese-pdf-ocr-toolkit

## MCP（ChatGPT 私人插件接入）

同一服务现在提供基础 Streamable HTTP `POST /mcp` 接口，并使用 `Authorization: Bearer <OCR_API_KEY>` 校验。

已实现 MCP 工具：`ocr_engine_status`、`ocr_submit_pdf_base64`、`ocr_job_status`、`ocr_get_markdown`。前者返回实际安装状态；提交工具接收 Base64 PDF，故暂不具备 ChatGPT 附件的无缝文件传输。工作流内原始扫描附件应先使用受支持的文件访问方式转为字节；未来可增加 ChatGPT 文件扩展。

参见 `mcp.template.json`：仅在 Render 真正部署成功、经 HTTPS 健康检查与工具调用验证后，将占位 URL 替换为实际地址，并更新现有私人插件的 `mcp.json`。插件端的 API key 应走连接时配置，不要写进 ZIP 或 GitHub。

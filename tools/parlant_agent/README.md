# 本地 Parlant 客服助手

在项目根目录使用 PowerShell，确保 Ollama 中已有 `qwen2.5:7b-32k` 和 `all-minilm`。也可以用 `INBOX_OLLAMA_MODEL` 指定其他支持工具调用的 Ollama 对话模型。首次启动会下载分词器。

```powershell
py -3.13 -m venv .codex-run/parlant-venv
.\.codex-run\parlant-venv\Scripts\python.exe -m pip install -r tools/parlant_agent/requirements.txt
.\.codex-run\parlant-venv\Scripts\python.exe tools/parlant_agent/agent.py
```

服务默认监听本机 8800 端口，内部工具使用 8818。后端和助手在同一台机器运行时，将目标后台用户的 `inbox_parlant_enabled` 设置为 `1` 即可启用。设置为 `0` 会恢复该用户原有的模型配置。如果要给整个后端指定服务，可配置 `INBOX_PARLANT_URL`，该环境变量优先。启用服务鉴权时，两端使用相同的 `PARLANT_ADMIN_API_KEY`。

在移动端私信会话点击「AI 拟回复」。每次生成使用独立临时会话，读取当前账号的提示词及该客户的聊天历史，返回可编辑草稿。长对话先分段生成交接摘要。模型能看到附件类型、文件名和已有配文。

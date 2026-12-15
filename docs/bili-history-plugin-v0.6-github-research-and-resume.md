# B站历史视频逐字稿与史料审校 V0.6.0（2026-12-15）

**ChatGPT私人插件**：https://chatgpt.com/plugins/plugins_6b20d0f81d088191bffffe5554118998

本次源代码与6+1项技能已实际上传并经Plugin Creator回读确认；版本 **0.6.0**，有42个文件、7项技能。本地MCP stdio单元测试返回16个工具；24项Python测试全部通过。完整源代码备份保存于升级对话附件，含 `runtime/`、`tests/`、`docs/github-research-2026-12-15.md`；GitHub仓库当前工作分支保留了可运行的基础ASR工作流，本档案记录新版插件身份和升级经验。

## GitHub核查涵盖的工程

- 实际音频/字幕获取：`yt-dlp/yt-dlp`（Unlicense）、`trtyr/bili2text`（MIT/Apache-2.0）、`Diorvh/codex-bilibili-subtitles`（MIT）、`ccBilly-aipm/bilibili-ai-subtitle`（MIT）、`XZXZZX-Ai/bilibili-mcp`（Apache-2.0）、`yutto-dev/yutto`（GPL-3.0，只参考不复制）。
- ASR与时间轴：`SYSTRAN/faster-whisper`（MIT）、`m-bain/whisperX`（BSD-2-Clause）、`modelscope/FunASR`（MIT，模型权重单独审核）、`k2-fsa/sherpa-onnx`（Apache-2.0）、`QwenAudio/SenseVoice`（MIT）。
- 中文错字建议：`shibing624/pycorrector`（Apache-2.0）；历史专名及数据修订需核实原音和史料。
- `SocialSisterYi/bilibili-API-collect`与`Nemo2011/bilibili-api`已归档，退出主依赖候选。

## V0.6.0新增及强化

1. B站UP主投稿精确枚举BV/AV/CID/P，严格BV排除，多P不漏。
2. 先读取播放器实际字幕，人工中文优先，AI中文其次；2026年Protobuf字幕元数据保守解析，已过合成二进制测试，**未完成真实登录态验收**。
3. 原始ASR可验证HTTP Range下载和SHA256、faster-whisper词时轴、词表、原文/SRT/JSON保留。
4. 旧版16条small+新版16条large-v3-turbo真实构件联合导入，验收16个BV、32个模型版本；逐25s生成445处模型异文候选区间，**不自动覆盖原话**。
5. 历史名物的正文修订需有来源、视频时间范围和`audio_checked=yes`；讲话者史实错误独立批注。中文短句优先语义停顿，时间轴根据实际词标记分级。
6. ZIP路径穿越、软链接与解压体积验证、字幕域名白名单、无签名URL/凭证持久化。

## 实测语音源

- 第一轮16条small成功：https://github.com/anming60101-netizen/historical-ocr-server/actions/runs/49499842081
- 第二轮16条large-v3-turbo成功：https://github.com/anming60101-netizen/historical-ocr-server/actions/runs/49545678819

下一次对话应优先读取已有字幕底本、上两条GitHub Actions及原会话V10校勘成果；Github构件按保留期过期，应优先保存有权处理的实际底本文件。此处为长期索引，不是对新环境连接状态的承诺。

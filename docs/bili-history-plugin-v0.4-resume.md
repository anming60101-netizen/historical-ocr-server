# B站历史视频转录插件 v0.4.0：跨对话续作入口

私人插件（已更新，不改变插件身份）：https://chatgpt.com/plugins/plugins_6b20d0f81d088191bffffe5554118998

账号插件原有 `bili-video-transcript` 总技能已更新；新增 `bili-cloud-asr`、`bili-history-proofread`、`bili-transcript-delivery`。打包的真实可执行脚本为 `runtime/cloud_asr.py`（官方播放接口、Range下载、哈希、ffmpeg、faster-whisper）、`runtime/history_qa.py`（史料限定名词订正、历史事实另注、语义短句和原字幕保留）、`runtime/collect_artifacts.py`（原版与新版GitHub构件汇总）、`runtime/make_github_workflow.py`（清单生成Actions矩阵，严格按BV排除）。

## 实测执行记录
- 已完成的16条原版全文ASR：https://github.com/anming60101-netizen/historical-ocr-server/actions/runs/49499842081
- 原版合并构件名：Bilibili-16-ASR-all-raw-transcripts；视频16/16成功。
- 第二轮大模型ASR任务：https://github.com/anming60101-netizen/historical-ocr-server/actions/runs/49545678819 。**下次必须实时查状态**。
- 本分支已拥有最初实测可运行的 `experiments/bili-asr/worker.py` 和 `.github/workflows/bili-asr-all.yml`。新插件包中的脚本为可移植整理版，使用前需要将其放入运行仓库。

## 上次的字幕目标与校勘规则
- UP主UID 318817608，原17部中精确排除 BV1dd4y1e76B 《世界货币体系所塑造并固化的金字塔结构，真的能大而不倒吗？》，余16部。
- 最终成果要求：原始全文TXT、SRT、逐段JSON、短句阅读稿、历史专名校勘CSV、史实证据与待复听清单。
- 讲述者说错史实，逐字稿保留原话，另加史实批注；机器字词错误通过语音对比和独立史料核对后订正。
- 1949年统计数字、十里店与张庄、柯鲁克与韩丁、师氏人物姓名、壬寅/癸卯学制等均属于要复核的高风险位置。
- 断句目标每句约25—40字，先按语义/标点和停顿拆分，不截断人名、机构、因果、引语。正文去时间码，SRT/JSON保留时间。

## 安全与可持续
- GitHub Actions可以保留真实音轨及ASR过程记录，**不要将B站签名播放URL、Cookie、敏感凭证写入公共GitHub工作流**。执行时动态访问官方播放接口。
- GitHub artifacts会过期。再次处理时先检索已存在的完整底本和校订稿，不可重复下载再造丢失已有人工订正。
- 插件的本地stdio MCP工具和账号内技能已保存，但本地MCP尚不代表 ChatGPT Web 云端服务已连接；优先使用可实际调用的GitHub Connector工具并核验每一步状态。

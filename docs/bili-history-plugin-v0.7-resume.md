# B站历史视频逐字稿插件 V0.7.0：GitHub增量审计与续作记录

实际更新日期：2026-12-15。已更新并回读确认同一个私人插件（没有新建替代版本）：
https://chatgpt.com/plugins/plugins_6b20d0f81d088191bffffe5554118998

插件身份：`plugins_6b20d0f81d088191bffffe5554118998`，版本 `0.7.0`；54个源码/文档文件、10项技能、19项本地stdio MCP工具。升级时发现0.6.1并行增加的 `ten-upstream-bili-intake`，已纳入V0.7.0而没有覆盖。

## 本轮基于真实GitHub项目的实际改动
- 参照 `XZXZZX-Ai/bilibili-mcp` 2026年1.14.3和1.14.7更新的故障案例，增加官方元数据旧接口412时的WBI签名回退，以及特定faster-whisper/PyAV组合健康检查。
- 参照AI字幕元数据与安全审计项目，B站AI字幕实施两次独立读取比对，校验时间戳及内容SHA256、语言、超出当前分P时长五秒以上的异常。
- 正式加入SRT逐条质量门：序号、时轴重叠、无效时长、显示行超长、阅读速度超限；结果单列JSON，不篡改原话。
- GitHub Actions 每个BV+P唯一命名，每份字幕必须与JSON和TXT原文保持一致。防止多P构件覆盖与混入错误字幕。
- 原有实际32套16视频*small / large-v3-turbo字幕已重新验收。32份SRT时轴硬错误总计0；small有4条语速提示和315个长行提示，large-v3-turbo有1条语速提示与451个长行提示。高精度ASR仍需史料校勘和人工听音判断。

## 真实验收结果
- 49项离线/综合单元测试通过。
- `MCP tools/list` stdio实际返回19项不同工具。
- 10项技能及4个manifest文件通过结构检查；GitHub Actions生成的YAML已通过PyYAML解析。
- 原16条ASR真实运行（small）：https://github.com/anming60101-netizen/historical-ocr-server/actions/runs/49499842081
- 第二套真实运行（large-v3-turbo）：https://github.com/anming60101-netizen/historical-ocr-server/actions/runs/49545678819

## 下次对话续作
1. 读取账户插件当前版本和用户已保存字幕V10及真实ASR构件，先检查GitHub Actions构件是否过期。
2. 依据新完整性门验证AI原生字幕，再对需要的片段做真实音频ASR；机器模型输出均保留且相互对照。
3. 对历史专名以原音和官方/原始史料校勘；讲话者自身错误另附证据，不因模型认为史实有误就改写其话。
4. 自然短句优先语义和真实词时轴，审校报告明确标记待听音位置。
5. 本插件带本地stdio MCP；要在ChatGPT网页端无条件启动云端识别仍须确认实际连接的执行工具。V0.7中的WBI回退、AI双读已完成模拟测试，真实登录态及412网络情景尚须在合适权限环境验证。

完整源码和GitHub许可审计均保存在私人插件V0.7.0的zip安装包及`docs/github-incremental-audit-2026-12-15-v0.7.md`中；当前公共GitHub仅保存研究索引，未发布版权可能受限的视频全文。

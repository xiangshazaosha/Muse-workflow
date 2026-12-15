---
name: muse-video
description: 用 Kimi WebBridge 联动 Muse，把一句话创意或分镜做成视频，从生成首帧到回收原片、剪辑交付。
---

# 一句话做视频

1. **策划**：生图前多想几种串起全片的办法，选最贴合故事的写进分镜。画面换了，什么还在继续，又怎样一路变化、推动故事，最后自然点题？声音、运镜都能接力；若想让一个动作跨过几个场景，可提前留好落点，后期用代码做成一段连续动效。Muse 每段按 10 秒策划，其他工具按各自时长，成片节奏随故事走。
2. **生图**：用当前可用的生图工具制作关键镜头首帧，已有合适的图就复用。首帧和镜头提示用同一编号。
3. **接通 Kimi WebBridge**：优先读取本机 `kimi-webbridge` 技能。Windows 用 `& "$env:USERPROFILE\.kimi-webbridge\bin\kimi-webbridge.exe" status` 检查，未运行用 `start`。缺组件先读 [Kimi 官方安装说明](https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-introduction)，按「Local Agent」配置本地桥和 Chrome/Edge 扩展，确认扩展已连接。
4. **交给 Muse**：通过桥打开已登录的 [Muse](https://muse.ai/)，上传对应首帧，等附件就绪再发。例如：「用 P01.jpg 作首帧，生成一段 10 秒视频：帆船破浪前行，镜头缓缓拉远露出船队，保持晨雾金光。按编号返回独立视频。」提交状态不明先查原会话，避免重复生成。
5. **接回剪辑**：下载原片，按编号核对画面，挑出最好的一段接到时间线上。按需要补镜、加动效和声音，回看成片，交付视频和原片位置。

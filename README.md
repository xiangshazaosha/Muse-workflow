# Muse工作流

用 Kimi WebBridge 接上 Muse，把一句话创意做成视频：策划主线、生成首帧、用 Muse 生视频、收回原片并剪辑。Muse 素材按每镜 10 秒规划，成片可按节奏自由裁剪。

## 使用方式

克隆仓库并以仓库根目录开新会话。也可以把整个 `.agents/skills/muse-video/` 文件夹复制到你现有项目根目录下的同一路径。

- **Codex**：打开项目根目录，在会话里输入 `$muse-video`，接着写你的创意。
- **Google Antigravity**：打开同一个项目，在 Agent 会话里说「请使用 muse-video 技能：把这个想法做成视频……」。如果没有自动识别，直接指定 `.agents/skills/muse-video/SKILL.md`。
- **例子**：「用 muse-video 把『一艘船从晨雾中驶出，带出百年港口变化』做成短片。先策划一个能把前后画面串起来的办法。」

实际生视频需要本机 Chrome/Edge 的 Kimi 浏览器扩展、本地桥接服务、可用的 Muse 登录状态，以及可用的首帧图片或生图工具。这是技能说明，不附带账号、视频素材或安装脚本。

参考：[Kimi 官方安装说明](https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-introduction) · [Codex 技能说明](https://learn.chatgpt.com/docs/build-skills) · [Antigravity 技能说明](https://antigravity.google/docs/skills/)\n
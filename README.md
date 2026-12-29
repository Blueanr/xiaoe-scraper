# xiaoe-scraper

**小鹅通课程视频一键批量下载器 —— 附带完整的浏览器爬虫 Skill**
**-- 可直接将文件扔给ai（一键启动）！！**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)

滚动加载、密码保护、超多个视频的课程页面？一行命令，全自动搞定。

---

## 目录

- [环境要求](#环境要求)
- [安装](#安装)
- [完整使用流程](#完整使用流程)
  - [第一步：启动调试浏览器](#第一步启动调试浏览器)
  - [第二步：打开课程页面并登录](#第二步打开课程页面并登录)
  - [第三步：一键下载（推荐）](#第三步一键下载推荐)
  - [第四步：分步模式（可选）](#第四步分步模式可选)
- [命令行参数](#命令行参数)
- [工作原理](#工作原理)
  - [整体架构](#整体架构)
  - [核心流程](#核心流程)
- [踩坑经验](#踩坑经验)
- [项目结构](#项目结构)
- [常见问题](#常见问题)
- [故障排除](#故障排除)
- [贡献](#贡献)
- [许可证](#许可证)

---

## 环境要求

| 工具 | 版本要求 | 检查命令 |
|------|----------|----------|
| Python | ≥ 3.10 | `python --version` |
| Microsoft Edge 或 Google Chrome | 本机安装任一即可 | `python -m xiaoe_scraper.browser` |
| ffmpeg | ≥ 4.0 | `ffmpeg -version` |

**ffmpeg** 必须在系统的 `PATH` 中。可以从 [ffmpeg.org](https://ffmpeg.org/) 下载，或通过包管理器安装。

> Windows 用户推荐：`winget install ffmpeg`，一行搞定。

---

## 安装

### Windows 一键安装

> 从旧版升级时请重新运行一次 `一键安装环境.bat`，安装分片并发所需的 `aiohttp`。手动安装可在项目虚拟环境中运行 `python -m pip install -e .`。

1. 在项目根目录双击 **`一键安装环境.bat`**，等待显示「安装完成」。请保留同目录下的 `install.ps1`。
2. 双击 **`启动下载器.bat`** 打开图形界面。以后只需运行启动脚本。

安装脚本会检查 Python 3.10+、Tkinter、系统浏览器和 FFmpeg，创建或复用 `.venv`，安装 Python 依赖并验证。缺少合适的 Python 或 FFmpeg 时，脚本会通过 Windows 的 `winget` 安装 Python 3.13 或 Gyan.FFmpeg，需要联网。若系统没有 `winget`，可从 Microsoft Store 更新「应用安装程序」。

程序优先使用系统已有的 **Microsoft Edge**，找不到时使用 Google Chrome。两者均未找到时会提示并停止，不会下载浏览器。Playwright 只需安装 Python 包。将项目复制到另一台电脑时，请跳过 `.venv`，在目标电脑上重新运行安装脚本。

### 手动安装

```bash
# 1. 克隆项目
git clone https://github.com/Blueanr/xiaoe-scraper.git
cd xiaoe-scraper

# 2. 在当前 Python 环境中安装依赖
python -m pip install -e .
```

> 不需要安装任何浏览器扩展。工具通过 CDP 协议（Chrome DevTools Protocol）连接 Edge 或 Chrome。

---

## 完整使用流程

### Windows 图形界面

在项目目录的 `.venv` 中安装依赖后，双击 `启动下载器.bat`。也可以在已激活虚拟环境的终端运行 `python -m xiaoe_scraper.gui`。

1. 粘贴课程链接，填写输出路径或点击「选择目录」。默认保存到当前目录下的 `videos`。
2. 点击「启动浏览器」并登录。若端口 9222 已有调试浏览器，程序会复用它。要从 Chrome 切换到 Edge，请先关闭占用该端口的调试 Chrome，再点击「启动浏览器」。两种浏览器使用各自独立的用户配置，首次使用 Edge 需要重新登录。
3. 在「并发下载」分别选择视频数（1～6，默认 3）和每个视频的分片数（1～8，默认 4）。点击「开始下载」，日志会显示分片进度、平均速度和完成耗时。
4. 点击「停止下载」会取消所有正在执行的下载，保留已完成的视频。再次使用相同目录和课程顺序启动任务会跳过已有文件。

以下为命令行使用方法。

### 第一步：启动调试浏览器

命令行模式需要先启用浏览器的远程调试接口。以下命令均使用独立用户目录。

**Windows** — 按 `Win + R`，输入：
```
msedge.exe --remote-debugging-port=9222 --user-data-dir="%LOCALAPPDATA%\xiaoe-scraper\Edge"
```

**macOS** — 打开终端：
```bash
open -na "Microsoft Edge" --args --remote-debugging-port=9222 --user-data-dir="$HOME/.xiaoe-scraper/Edge"
```

**Linux**：
```bash
microsoft-edge --remote-debugging-port=9222 --user-data-dir="$HOME/.xiaoe-scraper/Edge"
```

> Windows 上也可以手动启动 Chrome：
> ```
> chrome.exe --remote-debugging-port=9222 --user-data-dir="%LOCALAPPDATA%\xiaoe-scraper\Chrome"
> ```

### 第二步：打开课程页面并登录

在新启动的浏览器窗口中：
1. 打开课程链接（例如 `https://u3oz5.xetslk.com/s/xQK7I`）
2. 如果需要登录，完成登录
3. 确认页面已显示课程目录

### 第三步：一键下载（推荐）

```bash
python -m xiaoe_scraper all "https://u3oz5.xetslk.com/s/xQK7I" \
    --password 1341 \
    --out ./videos/
```

工具会自动完成以下操作：
- 连接到 Edge 或 Chrome
- 自动输入课程密码
- 滚动加载全部课程（包括虚拟滚动加载的隐藏条目）
- 提取每个视频的标题和资源 ID
- 逐个打开视频页，获取 HLS 播放列表，并行下载分片后按原顺序封装为 MP4

下载完成后，所有 `.mp4` 文件按 `序号_课程标题.mp4` 的命名保存到输出目录。

**实战示例**：

```bash
# 下载到 D 盘的"卓越增长视频"文件夹
python -m xiaoe_scraper all "https://u3oz5.xetslk.com/s/xQK7I" \
    --password 1341 \
    --out "D:/卓越增长视频/"

# 如果课程没有密码保护
python -m xiaoe_scraper all "https://example.xetslk.com/s/xxxxx" \
    --out ./videos/
```

### 第四步：分步模式（可选）

如果你希望先查看课程列表再决定下载哪些，可以分两步操作：

**步骤 A — 提取课程元数据**：

```bash
python -m xiaoe_scraper extract "https://u3oz5.xetslk.com/s/xQK7I" \
    --password 1341 \
    -o items.json
```

生成的 `items.json` 包含视频 ID、标题和播放页地址。下载时请保留 `video_url`。若旧清单缺少这个字段，请重新提取。

```json
[
  {"id": "v_123", "name": "1.视频剪辑流程", "video_url": "https://example.h5.xiaoeknow.com/p/course/video/v_123?product_id=p_456"}
]
```

**步骤 B — 下载视频**：

```bash
python -m xiaoe_scraper download items.json -o ./videos/ -j 3 -s 4
```

你可以在步骤 B 之前编辑 `items.json`，删除不需要的视频条目。

---

## 命令行参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--password`, `-p` | `""` | 课程解锁密码 |
| `--out`, `-o` | `./videos` | 视频输出目录 |
| `--cdp` | `http://localhost:9222` | Edge 或 Chrome 远程调试地址 |
| `--concurrency`, `-j` | `3` | `all` 和 `download` 同时下载的视频数，范围 1～6；设为 1 可逐个下载 |
| `--segments`, `-s` | `4` | `all` 和 `download` 每个视频的并发分片数，范围 1～8；设为 1 使用原来的 FFmpeg 直接下载模式 |

三个子命令：

| 命令 | 用途 |
|------|------|
| `all` | 提取 + 下载，一步完成 |
| `extract` | 只提取课程列表，输出到 JSON |
| `download` | 从 JSON 文件批量下载 |

---

## 工作原理

### 整体架构

```
┌──────────────┐    CDP 协议    ┌───────────────┐    ffmpeg    ┌────────────┐
│ Edge/Chrome  │◄──────────────►│ xiaoe-scraper  │────────────►│  .mp4 文件 │
│ (9222 端口)  │                │  (Playwright)  │             │ (本地磁盘) │
└──────────────┘                └───────────────┘             └────────────┘
```

### 核心流程

1. **连接浏览器** — 通过 CDP 连接到已打开的 Edge 或 Chrome，复用你的登录态
2. **自动解锁** — 检测页面是否需要密码，自动填写并提交
3. **加载目录** — 专栏页滚动加载列表；`/p/course/ecourse/` 页面逐个切换子课程，展开章节并等待小节加载完成
4. **提取数据** — 专栏页读取 `SingleItemList`，分章课程从小节中过滤出视频并按资源 ID 去重，使用当前店铺地址和课程参数生成播放页链接
5. **并发下载** — 浏览器按顺序获取各视频的 `.m3u8` 播放列表。对于支持的点播列表，程序复用连接并行下载 TS 或 fMP4 分片，全部就绪后用 FFmpeg 按播放列表顺序封装。主播放列表、直播、字节范围等不支持的格式自动交给 FFmpeg 直接处理。

---

## 踩坑经验

以下是开发过程中遇到的 6 个关键问题和解决方案：

| # | 问题 | 原因 | 解决方案 |
|---|------|------|----------|
| 1 | **只抓到 8 个视频** | 小鹅通使用虚拟滚动，DOM 只渲染可见条目 | 反复调用 `window.scrollTo(0, body.scrollHeight)`，等 DOM 稳定后再统计数量 |
| 2 | **找不到下载链接** | 课程列表是 Vue SPA，没有 `<a href>` 标签 | 直接读 Vue 组件树：`el.__vue__.$store.SingleItemList`，用 `resource_id` 构造视频 URL |
| 3 | **中文标题乱码** | Playwright 的 JS 求值通道会损坏 Unicode surrogate | 浏览器端用 `btoa(encodeURIComponent(text))` 转 base64，Python 端再解码 |
| 4 | **m3u8 链接过期** | CDN 签名 URL 有效期仅约 10 分钟 | 每获取一个 m3u8 立刻 ffmpeg 下载，不等其他视频 |
| 5 | **点击后元素失效** | SPA 导航导致 Playwright 的 ElementHandle 变 stale | 不用 ElementHandle 反复点击；先提取全部 ID，再逐个 `page.goto(video_url)` |
| 6 | **ffmpeg 报 httpproxy 错误** | Windows 代理环境下 ffmpeg 无法连接 | 在 ffmpeg 命令中显式添加 `httpproxy` 到协议白名单 |

---

## 项目结构

```
xiaoe-scraper/
├── xiaoe_scraper/
│   ├── __init__.py          # 包元数据
│   ├── __main__.py          # python -m 入口
│   ├── cli.py               # 命令行界面
│   ├── browser.py           # 查找系统 Edge 或 Chrome
│   ├── gui.py               # 图形界面
│   ├── extractor.py         # 课程元数据提取（CDP→解锁→滚动→数据提取）
│   ├── hls.py               # HLS 分片并发下载和重试
│   └── downloader.py        # 获取播放列表、调度视频和封装 MP4
├── 一键安装环境.bat          # Windows 安装入口
├── install.ps1              # 环境检查和依赖安装
├── 启动下载器.bat            # Windows 图形界面入口
├── README.md                # 项目文档
├── LICENSE                  # MIT 许可证
├── requirements.txt         # 依赖列表
├── pyproject.toml           # 安装配置
└── .gitignore
```

---

## 常见问题

**Q: 必须登录吗？**

是的。在启用远程调试的浏览器中打开课程页面并登录，工具会复用你的登录态。

**Q: 支持哪些平台？**

所有小鹅通（xiaoe-tech）搭建的课程平台。URL 中通常包含 `h5.xet.pomoho.com`、`xetslk.com` 或 `xiaoeknow.com`。

**Q: 能下载其他内容吗（PDF、音频）？**

目前仅支持视频。分章课程中的文档和题库会自动跳过。

**Q: 为什么不直接调 API？**

小鹅通的 API 需要客户端生成的签名参数。通过真实浏览器操作更稳定，也不容易被反爬。

**Q: m3u8 链接多久过期？**

约 10 分钟。所以工具采用"边采边下"策略，不会先存链接再下载。

**Q: 支持断点续传吗？**

目前不支持。如果下载中断，重新运行命令，已下载的文件会自动跳过。

**Q: 为什么网页播放很快，下载却要等很久？**

播放器缓冲少量分片即可开始播放，完整下载需要取回全部分片并封装成 MP4。优先加速单个视频可用 `-j 1 -s 4`，批量下载可用默认的 `-j 3 -s 4`。所有视频共享最多 12 个分片下载连接。实际速度取决于带宽和服务端限制；遇到限流时请降低并发。

分片暂存在输出目录的 `.hls-*` 子目录，封装期间需要同时容纳分片和 MP4，请预留约两倍于正在处理的视频大小的空间。正常完成、失败或点击停止后会清理临时目录。网络超时或部分临时服务错误会自动重试两次。若网络环境或磁盘空间不适合分片并发，可将分片数调为 1。

---

## 故障排除

| 现象 | 解决方法 |
|------|----------|
| `Connection refused` 连接被拒绝 | 点击「启动浏览器」或按第一步启动调试浏览器 |
| 只下载到 8 个视频 | 目录没有完全加载。确认"目录"标签页已激活，在页面手动滚动到底部再试 |
| `ffmpeg: command not found` | 安装 ffmpeg 并确保在 PATH 中 |
| 下载后无法播放 | 大概率是 m3u8 签名过期。大文件 (~1GB) 下载时间较长，重新运行重试该视频 |
| 中文终端乱码 | Windows 终端编码问题。运行前执行 `chcp 65001`，文件系统中的文件名不受影响 |

---

## 贡献

欢迎贡献！以下方向尤其需要帮助：

- **站点适配** — 针对不同小鹅通站点的特定配置
- **断点续传** — 中断后可从断点继续下载
- **更多内容类型** — PDF、音频、直播回放下载

提交 PR 前请先开 issue 讨论。

---

## 许可证

MIT — 详见 [LICENSE](LICENSE)。

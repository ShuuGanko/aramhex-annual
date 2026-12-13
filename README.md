# 海斗年度报告

**[⬇ 下载最新版](https://github.com/ShuuGanko/aramhex-annual/releases/latest)** —— 解压双击就能用，不需要装 Python

把英雄联盟国服「海克斯大乱斗」的战绩，做成一册 **23 张竖版图片**的报告。

输入 `名字#编号`，等一分钟，`picture\` 下面就多出一个文件夹，
里面有封面、本命英雄、海克斯偏好、胜率走势、作息、开黑搭子……
直接发朋友圈、贴吧、B 站动态。

> 非官方工具，与腾讯、Riot Games 无关。

> ⚠️ **依赖非公开接口，可能随时失效**
>
> 本工具通过英雄联盟客户端的 **SGP 战绩接口**（`match-history-query/v1/...`）取数。
> 这个接口没有公开文档，**腾讯改版就会失效**，只能等发版修复。
> 目前在国服客户端 **16.24** 上实测可用，**后续版本未知**。
> 若遇到「已读取 0 局」或接口报错，多半是接口变了，欢迎提 issue。

![界面](docs/preview.png)

---

## 下载与使用

1. 打开 **[Releases](https://github.com/ShuuGanko/aramhex-annual/releases/latest)**，下载 `AramHex-Annual-*.zip`（约 31 MB）
2. 解压到任意目录
3. **先打开英雄联盟客户端（WeGame）并登录**
4. 双击 `海斗年度报告.exe`，输入「名字#编号」，点「生成报告」
5. 等 1～2 分钟，图片在 `picture\名字#编号\` 里

> Windows 提示「已保护你的电脑」是因为没有数字签名，点「更多信息」→「仍要运行」。

## 更新记录

| 版本 | 说明 |
|---|---|
| **v1.0.5** | 稳定性：少局数不再崩（1 局也能出图）、超长名字不再溢出、游戏里复制 ID 带的隐藏字符自动清理、断网/无写权限提示说人话 |
| v1.0.4 | 修复**跨大区玩家**一直显示「没有海斗记录」（SGP 按大区分节点，之前只看状态码选错节点） |
| v1.0.3 | 修复下载的 exe 连不上客户端（一直卡在「正在连接」）；改用 psutil 读端口，不再依赖 PowerShell |
| v1.0.2 | 修复客户端未开启时界面**永久卡死**；错误提示更直白 |
| v1.0.1 | 首个由 GitHub Actions 自动构建的版本；海克斯图标补齐到 320 个 |
| v1.0 | 首个版本（图标不齐，已下架） |

---

## 特性

- **一个 exe，双击即用** —— 不需要装 Python，不需要任何依赖
- **输入 ID 就能查任何人**，不局限于自己登录的账号
- **23 页报告**：封面 / 故事的开始 / 总量 / 本命英雄 / 英雄池 / 海斗特产 / 趣味习惯 / 胜率最高 /
  胜率最低 / 走势 / 海克斯 / 海克斯胜率 / 作息 / 时段胜率 / 月份 / 最疯狂一天 / 连胜 /
  棱彩 / 个人纪录 / 高光 / 开黑搭子 / 装备 / 最后一页
- **文案自动推导** —— 称号（输出型射手 / 前排铁壁 / 团队奶妈）、副标题（比同局的人多打 10% 伤害）、
  标签（五杀收割机 / 英雄池深不见底）都是从数据算出来的，不是模板填空

---

## 原理

不走截图识别，直接读本地客户端提供的战绩接口：

```
名字#编号
   ↓ LCU  GET /lol-summoner/v1/alias/lookup?gameName=&tagLine=
puuid
   ↓ SGP  GET /match-history-query/v1/products/lol/player/{puuid}/SUMMARY
         Authorization: Bearer <entitlements token>
最近 1000 局 → 过滤 queueId=2400 → 聚合 → 排版 → 23 张 PNG
```

- 客户端必须是**运行中且已登录**的状态，凭证从客户端本地接口取
- 只读取**当前用户自己有权访问**的数据，只连本机 `127.0.0.1`
- 不注入、不读内存、不修改游戏

---

## 使用

### 打包版（推荐）

```
海斗年度报告\
  海斗年度报告.exe
  使用说明.txt
  致谢与许可.txt
  picture\        ← 报告生成在这里
```

双击 exe → 填 ID → 点「生成报告」。

### 从源码运行

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 图形界面
.venv\Scripts\python app.py

# 命令行（不弹窗）
.venv\Scripts\python pages.py --riot-id "秋雨雁行#00000"
.venv\Scripts\python pages.py                     # 用当前登录的账号
```

### 打包成 exe

```powershell
.venv\Scripts\pip install -r requirements.txt pyinstaller
.venv\Scripts\python build.py --version v1.0.3
```

产物在 `release/`：exe + 使用说明 + 打好的 zip。

> 推送 `v*` 标签会触发 GitHub Actions 自动打包发版，见 `.github/workflows/build.yml`。

---

## 目录结构

```
app.py            图形界面（tkinter）
pages.py          23 页排版 + 进度回调
gen.py            单页渲染引擎（字体、图标、圆角卡片、渐变）
lcu_report.py     数据层：LCU 连接、ID 解析、SGP 拉取、聚合
branding.py       署名配置（改一个文件，界面和图片同时生效）
data/             英雄/装备/海克斯的名称与图标（来源见 ATTRIBUTION.md）
docs/             README 用的截图
sample_stats.json 命令行演示用的假数据（虚构玩家，不是真实战绩）
build.py          一键打包（支持 --version）
使用说明.txt        随 exe 分发的用户手册
致谢与许可.txt       随 exe 分发的引用声明
licenses/         上游项目的许可证原文
```

---

## 已知限制

| 限制 | 原因 |
|---|---|
| 只统计客户端给的最近 **1000 局** | SGP 接口的服务端上限，`startIndex=1000` 直接返回空 |
| 只支持**国服** | SGP 节点都是 `*.lol.qq.com` |
| 没有**隐藏分** | 那个数据在官方服务里，客户端接口拿不到；第 09 页用滚动胜率替代 |
| 客户端必须开着 | 凭证来自本地客户端，没有它就查不了 |
| **接口可能随时失效** | SGP 是非公开接口，腾讯改版即失效；目前仅在国服 **16.24** 实测通过，后续版本未知 |
| 国服节点写死 | `SGP_SERVERS` 里 7 个国服地址硬编码，换节点需发版 |

---

## 协议与致谢

- 本仓库源码：**MIT**，见 [LICENSE](LICENSE)
- 用到的上游项目、静态资料与素材来源：见 [ATTRIBUTION.md](ATTRIBUTION.md)

> ⚠️ **重要**：GitHub 会把这个仓库标成 MIT，但 `data/` 下的
> 英雄/海克斯/装备**图标与名称版权归腾讯与 Riot Games**，不在 MIT 授权范围内。
> 你可以自由使用本项目的代码，但不能把这些素材当成自己的拿去商用。

特别感谢 [czgreat/aramhex](https://github.com/czgreat/aramhex)，
本项目的静态资料、图标和模式识别思路都来自它。

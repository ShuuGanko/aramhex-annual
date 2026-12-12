# 引用与致谢

本项目在**数据格式、静态资料和部分实现思路**上参考了下面这些项目和来源。
如果你要分发、修改或二次发布，请一并保留本文件。

---

## 1. czgreat/aramhex —— 主要参考

- 仓库：https://github.com/czgreat/aramhex
- 协议：**MIT**（上游原文见 [`licenses/LICENSE-aramhex.txt`](licenses/LICENSE-aramhex.txt)）
- 简介：只截屏识别、不接客户端的英雄联盟「海克斯大乱斗」桌面助手

### 实际复用了什么

| 类别 | 具体文件 / 内容 |
|---|---|
| 静态资料 | `data/static_bundled.json`、`data/bundled/augments.json`、`data/bundled/heroes.json` |
| 图标 | `data/hero_icons.json`、`data/item_icons.json`、`data/client_icons.json` |
| 模式识别 | 海斗在客户端里的内部代号是 `KIWI` / `queueId 2400`，这个结论来自 aramhex 的 `fetch_kiwi_augments` |
| 海克斯 ID 体系 | 与腾讯 `kiwi_augments.json` 的 `augmentID` 完全一致 |

### 没有复用 / 已主动剔除的部分

- **源码**：`gen.py`（排版引擎）、`pages.py`（22 页）、`lcu_report.py`（数据层）全部为本项目自写，没有复制 aramhex 的代码。
- **胜率统计数据**：`bundled/heroes.json` 原本带有 `win_rate` / `games` / `rank` / `pick_rate` 字段，
  这些属于 [czgreat/aramhex-data](https://github.com/czgreat/aramhex-data)（**CC BY-NC 4.0，禁止商用**）。
  本项目只用到英雄名字，**已把这些统计字段全部剔除**，也删除了 `bundled/meta.json`（统计口径说明），
  所以本仓库不包含任何 CC BY-NC 内容。

> ⚠️ 如果你从本仓库派生并想把胜率数据加回来，那部分必须遵守 CC BY-NC 4.0，
> 也就是**不能用于商业用途**。

---

## 2. LeagueAkari

- 仓库：https://github.com/LeagueAkari/LeagueAkari
- 用途：**SGP 战绩接口**（`match-history-query/v1/products/lol/player/{puuid}/SUMMARY`）的发现参考

没有复制其代码，只是通过它的安装包确认了这个接口的存在与调用形态。
本项目的 `lcu_report.py` 是照着这套接口自己实现的，包含限流重试、去重、缓存等处理。

---

## 3. 腾讯 / Riot 的游戏数据

- 英雄、海克斯、装备的**名称、图标、描述、稀有度**，版权归腾讯（国服）与 Riot Games 所有
- 来源：
  - 英雄/装备名称与图标、海克斯中文名：`game.gtimg.cn`（经 czgreat/aramhex 整理）
  - **海克斯彩色图标**（`data/augment_icons/`，237 张）：`raw.communitydragon.org` 的
    `cherry-augments.json` + `augmentLargeIconPath`，属于 Riot 官方公开的客户端资源
- 本项目仅用于**非商业的玩家展示**，不声称拥有这些素材的任何权利
- 若权利人认为使用不当，联系后会立即移除相关文件

---

## 4. 免责声明

本项目是玩家自制的非官方工具，**与腾讯、Riot Games 没有任何关系**，
未获得其授权、认可或背书。

数据来自本地客户端提供的接口，仅供玩家查看自己的对局记录使用。

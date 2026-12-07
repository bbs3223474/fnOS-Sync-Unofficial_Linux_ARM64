# fnOS Sync（非官方） · Linux ARM64

面向 **银河麒麟 V10 / 统信 UOS 20（ARM64 / aarch64，飞腾、鲲鹏等平台）** 的
fnOS NAS 文件同步客户端。功能对标飞牛官方「飞牛同步」桌面端：
双向 / 仅上传 / 仅下载、变更检测、过滤规则、冲突处理、本地历史版本、
托盘常驻与开机自启。

- 包名 / 命令：`fnos-sync-unofficial`
- 本仓库为**独立实现，非飞牛官方产品**，与飞牛（fnOS）无隶属关系
- 底层使用 fnOS 自带的 **WebDAV 服务**（默认 5005）传输，NAS 端无需安装组件
- 可选安装 **WebDAV同步校验服务端** fpk，实现远端 MD5 精确比对

![主界面](docs/images/ui-main.png)

## 安装

```bash
# 银河麒麟 / 统信 UOS（ARM64）
sudo apt install ./fnos-sync-unofficial_1.2.2_arm64.deb
# 或
sudo dpkg -i fnos-sync-unofficial_1.2.2_arm64.deb && sudo apt -f install
```

安装后：

- 开始菜单 → **飞牛同步（非官方）**（或终端执行 `fnos-sync-unofficial-gui`）
- 命令行工具：`fnos-sync-unofficial`
- 后台服务：`systemctl --user enable --now fnos-sync-unofficial.service`

依赖：`python3 (>= 3.7)`；推荐 `python3-pyqt5`（完整界面）、
`python3-tk`（备用界面）、`libnotify-bin`（桌面通知）。
缺少 PyQt5 时会自动退回 Tk 界面。

> 从旧包 `fnos-sync` 升级时，包名已变更，需先 `apt remove fnos-sync`；
> 旧用户数据目录不会自动迁移，见「数据与配置位置」。

## 快速开始

1. **在 NAS 上开启 WebDAV**：fnOS「设置 → 文件共享协议 → WebDAV」，记下端口（默认 5005）。
2. 打开「飞牛同步（非官方）」，点击 **设置**，填写 NAS 地址与 fnOS 账号密码，点 **测试连接**。
3. 点击 **＋ 新建**，选择本地文件夹与 **WebDAV 路径**，选择同步模式。
4. 保存后立即开始首次同步；之后本地有变化立即同步，空闲时按任务的“空闲调度规则”检查远端。
5. 关闭窗口会最小化到托盘，同步继续。

> **WebDAV 路径怎么填**：WebDAV 根目录是「共享」列表，不是磁盘根。
> 例如磁盘上的 `/vol1/1002/图片`，在 WebDAV 中可能是 `/团队文件-图片`。
> 可执行 `fnos-sync-unofficial discover`，或在「设置 → 测试连接」后查看根目录。

命令行同样可以配置：

```bash
fnos-sync-unofficial config server --url http://192.168.1.10:5005 --username alice --password-stdin
fnos-sync-unofficial task add --name 工作文档 --local ~/Documents --remote /我的文件/工作 --mode two-way
fnos-sync-unofficial daemon
fnos-sync-unofficial status
```

## 远端 MD5 精确校验（可选）

fnOS 的 WebDAV 不提供内容哈希。安装 fpk 后，NAS 端可**按需**索引 MD5，
客户端可逐文件精确比对，不再只靠大小/mtime 猜测：

1. 应用中心 → 手动安装 `syncchecksum_1.0.6_all.fpk`；
2. 设置访问令牌（8–64 位可见字符，不含空格）；
3. 应用设置 → 授权目录，添加要校验的目录，例如 `/vol1/1002/图片`
   （文件管理 → 右键文件夹 → 详细信息 → 复制原始路径）；
4. 客户端配置：

```bash
fnos-sync-unofficial config server \
  --agent-url http://<NAS_IP>:5123 --agent-token-stdin
fnos-sync-unofficial task add ... --agent-root /vol1/1002/图片
fnos-sync-unofficial task reset <任务>   # 清除旧基线，重新精确比对
```

- 服务只在首次精确比对/手动请求时读盘，**不后台定时扫描**，减少硬盘唤醒；
- 只读接口 + 令牌鉴权 + 授权目录白名单；
- 详见 [校验服务 fpk](docs/校验服务fpk.md)。

## 功能特性

- **三种同步模式**：双向、仅上传、仅下载；单向模式默认不传播删除，可改为镜像。
- **三方比对**：基线 + 本地 + 远端，只传真正变化的文件，二次同步零流量。
- **按需 MD5**：可接校验服务做精确比对；未安装时按大小建立基线。
- **本地变更检测**：默认每 15 秒扫描本地元数据，本地无变化不访问 NAS；
- **空闲调度规则**：每个任务可配置多条“空闲 X 分钟后每 Y 分钟”，默认 5/60，支持 30/120 等退避。
- **冲突处理**：较新/本地/远端/两侧保留（冲突副本），可手动抉择。
- **精细过滤**：通配符、目录规则、隐藏文件、大小上下限；加规则不误删对侧文件。
- **可靠传输**：上传临时文件+MOVE，下载临时文件+原子替换；失败重试、断点续传。
- **重命名/移动复用**：配置校验服务后，按 MD5 识别改名/移动，NAS 端用 WebDAV MOVE、本地用 rename，不再删除重传。
- **本地历史版本**：覆盖/删除前备份，可配置份数与天数。
- **独立限速**：上传、下载分别设置，可选 KB/s、MB/s、kbps、Mbps。
- **多任务调度**：每任务独立规则、独立启停；任务编辑采用「基本 / 同步 / 过滤 / 调度」选项卡，支持**全局暂停**与**单任务暂停**。
- **托盘常驻**：状态、立即同步、暂停全部、设置、退出。
- **局域网发现**：`fnos-sync-unofficial discover`。
- **完整 CLI**：`status / task / sync / config / conflicts / history / logs / doctor`，
  支持 `--json`。
- **无第三方 Python 依赖**：标准库实现。

## 三种同步模式

| 模式 | 行为 | 删除语义 |
| --- | --- | --- |
| 双向同步 | 两端互为镜像，新增、修改、删除都同步 | 默认双向传播删除，可关闭 |
| 仅上传 | 只把本地新增/修改上传到 NAS | 本地删除不删除 NAS 文件（可改为镜像） |
| 仅下载 | 只把 NAS 新增/修改下载到本地 | NAS 删除不删除本地文件（可改为镜像） |

## 调度规则（空闲后同步）

每个同步任务都可以单独设置多条规则，形如“空闲 5 分钟后每 60 分钟同步一次”：

- 默认规则：**空闲 5 分钟后每 60 分钟**；
- 可添加多条，例如 5:60、30:120；新增规则的空闲时长和间隔**不得短于上一条**；
- 本地无修改达到“空闲”时长后，才开始按“间隔”检查/同步远端；
- **手动「立即同步」或本地文件变化触发同步后，重新计时**；
- 规则适用于“远端检查”，本地变化始终会立即触发同步。

界面：新建/编辑任务 → **调度规则**，可增删规则；命令行：

`ash
fnos-sync-unofficial task add ... --schedule 5:60 --schedule 30:120
`

## 暂停与硬盘休眠

- **暂停同步全部**：停止所有任务的自动调度（手动「立即同步」仍可用）。
- **单任务暂停**：任务卡片与详情页都有「暂停/继续」，只影响该任务。
- 客户端本地检测默认 15 秒一次；远端检查由每个任务的“空闲调度规则”控制。
- 校验服务不后台扫描，仅按需读盘。

## 命令行速查

```bash
fnos-sync-unofficial status                 # 服务、连接与任务状态
fnos-sync-unofficial task list              # 任务列表
fnos-sync-unofficial task pause  <任务>      # 暂停单任务自动同步
fnos-sync-unofficial task resume <任务>      # 恢复
fnos-sync-unofficial task reset  <任务>      # 清除基线，下次重新比对
fnos-sync-unofficial sync --dry-run         # 预演
fnos-sync-unofficial sync 工作文档           # 立即同步
fnos-sync-unofficial conflicts list
fnos-sync-unofficial conflicts resolve 3 --keep local
fnos-sync-unofficial history
fnos-sync-unofficial logs -n 200
fnos-sync-unofficial doctor
```

## 数据与配置位置

| 路径 | 内容 |
| --- | --- |
| `~/.config/fnos-sync-unofficial/config.json` | 服务器与任务配置（0600，密码加密） |
| `~/.local/share/fnos-sync-unofficial/state.db` | 基线、任务状态、历史、冲突 |
| `~/.local/share/fnos-sync-unofficial/versions/` | 本地历史版本 |
| `~/.local/share/fnos-sync-unofficial/logs/` | 日志（2 MB × 3 份滚动） |
| `~/.local/share/fnos-sync-unofficial/run/daemon.sock` | 后台 IPC（0600） |

旧版本目录 `~/.config/fnos-sync` 与 `~/.local/share/fnos-sync` 不会自动迁移；
如需保留，可在同一台机器上复制：

```bash
cp -a ~/.config/fnos-sync ~/.config/fnos-sync-unofficial
cp -a ~/.local/share/fnos-sync ~/.local/share/fnos-sync-unofficial
```

## 从源码构建

```bash
python3 assets/make_icons.py          # 生成图标（需要 Pillow，仅构建期）
python3 build_deb.py --arch arm64     # 产出 dist/fnos-sync-unofficial_1.2.2_arm64.deb
python3 server/build_fpk.py           # 产出 dist/syncchecksum_1.0.6_all.fpk
```

`build_deb.py` 纯 Python 实现 ar + tar.gz 打包，打包后自校验 control 字段、
md5sums、路径前缀、属主与必需文件。详见 [构建与打包](docs/构建与打包.md)。

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

包含自研模拟版 fnOS WebDAV 服务器，覆盖上传/下载/冲突/删除/过滤/断点/鉴权/
后台调度/MD5 校验/两种界面等 **98 个用例**。详见 [测试报告](docs/测试报告.md)。

## 项目结构

```
src/fnos_sync/        # 应用源码（模块名保持不变）
  config.py           # 配置模型
  crypto.py           # 凭据本地加密
  webdav.py           # WebDAV 客户端
  engine.py           # 三方比对同步引擎
  store.py            # SQLite 基线/历史/冲突
  daemon.py           # 调度、本地变更检测、IPC
  client.py           # IPC 客户端
  cli.py              # 命令行
  discover.py         # 局域网发现
  gui/                # PyQt5 + Tk
server/fnos-sync-agent/   # 校验服务 fpk 工程（appname=syncchecksum）
packaging/debian/     # deb 打包素材
assets/               # 图标
tests/                # 测试
docs/                 # 文档
build_deb.py          # deb 构建与校验
```

## 兼容性

- 银河麒麟桌面操作系统 V10（SP1/SP2，ARM64）
- 统信 UOS 20（ARM64）
- 其他 Debian/Ubuntu 系 ARM64（Python ≥ 3.7，WebDAV 可用）
- 桌面环境：UKUI / DDE / GNOME / KDE（X11 与 Wayland 均可）

## 已知限制

本项目不是飞牛官方客户端：

- 不支持 **FN ID** 中继与 **2FA**（WebDAV Basic 认证限制）；2FA 账号请用专用账号。
- 本地检测与远端检查均为轮询，不是毫秒级事件推送。
- 整文件传输，无块级增量/分块续传。
- 不提供文件管理器角标、自动更新；升级通过 `apt`。
- 不保留 NAS 端历史版本，依赖 fnOS 快照/回收站。
- 未安装校验服务时，首次基线按“大小相同”判断，存在同大小不同内容被跳过的理论风险。

完整说明见 [安全与限制](docs/安全与限制.md) 与 [功能对照](docs/功能对照.md)。

## 文档

- [功能对照（官方 vs 本客户端）](docs/功能对照.md)
- [安装与卸载](docs/安装与卸载.md)
- [使用手册](docs/使用手册.md)
- [校验服务 fpk](docs/校验服务fpk.md)
- [架构设计](docs/架构设计.md)
- [构建与打包](docs/构建与打包.md)
- [兼容性说明](docs/兼容性说明.md)
- [测试报告](docs/测试报告.md)
- [真机测试报告](docs/真机测试报告.md)
- [安全与限制](docs/安全与限制.md)

## 许可

MIT License。本项目与飞牛（fnOS）官方无隶属关系，
「飞牛」「fnOS」等名称与标识归其权利人所有。

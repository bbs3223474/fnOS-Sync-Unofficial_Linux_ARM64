# WebDAV 同步校验服务端（fpk 源码）

为桌面同步客户端提供远端文件 MD5 校验，避免只能按“大小/文件名”猜测。
应用在 fnOS 上以专用用户运行，只读授权目录，不参与文件传输。

- appname：`syncchecksum`
- 显示名：WebDAV同步校验服务端
- 版本：1.0.6
- 开发者/发布者：Asahi380_dsh
- 端口：5123/TCP
- 依赖：系统 `python3`（不再声明 `python312` 运行时应用）

## 目录结构

```
.
├── syncchecksum/                # fnpack 项目
│   ├── manifest                 # 应用元数据
│   ├── app/agent/agent.py       # 校验服务（标准库 HTTP + SQLite 缓存）
│   ├── cmd/                     # 生命周期脚本
│   │   ├── main                 # start/stop/status
│   │   ├── install_callback     # 写入访问令牌
│   │   ├── config_callback      # 修改令牌并重启
│   │   └── uninstall_init
│   ├── config/
│   │   ├── privilege            # run-as=package
│   │   └── resource
│   ├── wizard/                  # 安装/设置向导
│   ├── ICON.PNG
│   └── ICON_256.PNG
├── build.sh                     # 构建入口
└── LICENSE
```

## 构建

需要飞牛官方 `fnpack`（1.3.x）：

```bash
# 下载 Linux x86 版本（ARM 机器可用 linux-arm 版）
curl -LO https://static2.fnnas.com/fnpack/fnpack-1.3.4-linux-amd64
chmod +x fnpack-1.3.4-linux-amd64
sudo mv fnpack-1.3.4-linux-amd64 /usr/local/bin/fnpack

./build.sh
# 产物：syncchecksum/fnos-sync-agent.fpk（文件名由 fnpack 按 appname 生成）
```

`build.sh` 实际执行：

```bash
cd syncchecksum
fnpack build --nosign
```

`--nosign` 生成的是本地调试包，不能上架应用商店；正式发布需申请开发者证书，
用 `fnpack build --key ... --cert ...` 签名。

> Windows 上 fnpack 会把 `cmd/*` 写成 0666，安装后脚本不可执行；
> 在 Linux/macOS 上构建即可保留 0755，或构建后修正 tar 中的权限位。

## 安装

1. 应用中心 → 左下角「手动安装」→ 选择 fpk；
2. 设置访问令牌（8–64 位可见字符，不含空格）与服务端口（默认 5123，范围 1024–65535）；
3. 应用设置 → 授权目录，添加要校验的目录，例如 `/vol1/1002/图片`
   （文件管理 → 右键文件夹 → 详细信息 → 复制原始路径）；
4. 服务默认监听 `5123`，需在防火墙/路由器放行（仅建议局域网使用）。

## 客户端配置

```bash
fnos-sync-unofficial config server \
  --agent-url http://<NAS_IP>:5123 --agent-token-stdin
fnos-sync-unofficial task reset <任务>
```

任务中的「NAS端原始路径」填授权目录的磁盘路径，例如 `/vol1/1002/图片`。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/v1/ping` | 版本、授权根目录、索引进度、缓存统计 |
| GET | `/v1/manifest?root=<path>` | 返回该根目录下已缓存的 MD5 清单 |
| POST | `/v1/rescan` | 请求扫描一次（不常驻扫描，避免唤醒硬盘） |

除 `/v1/ping` 外均需 `X-Auth-Token` 或 `Authorization: Bearer <token>`。

## 安全设计

- 只读：没有上传、删除、写文件接口；
- 目录白名单：只允许 `TRIM_DATA_ACCESSIBLE_PATHS` 中用户授权的路径，越界 403；
- 令牌常量时间比较；令牌保存在应用配置目录（0600）；
- 不后台定时扫描，只在客户端请求时读盘，减少硬盘启停。

## 许可

MIT，见 `LICENSE`。本项目为独立实现，与飞牛官方无隶属关系；
「飞牛」「fnOS」等名称归其权利人所有。

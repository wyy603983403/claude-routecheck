# Claude RouteCheck

适合 macOS 和 Windows 的只读网络巡检工具。换节点、更新订阅或换 Wi-Fi 前后各留一份记录，就能看到系统代理和公网出口有哪些变化。使用 Mihomo 时，还能检查 TUN、当前代理组选择和指定域名的现有连接规则。

这是独立开源项目。你可以查看现有的 Claude 域名连接，也可以用同样的方法检查其他域名。

每项结果都标明来源。出口探测失败时记为未知。DNS 和 WebRTC 可以录入同一轮浏览器实测值，供前后比较。

## 使用

需要 Python 3.9 或更新版本。公网出口检测还需要 macOS 或 Windows 自带的 curl。无需安装 Python 依赖。下面的命令在 Windows PowerShell 可以用 `py -3` 代替 `python3`。

仅检查系统代理：

```sh
python3 routecheck.py check
```

启用公网出口检测并对比两轮：

```sh
mkdir -p reports
python3 routecheck.py check --online --expect SG --save reports/before.json
python3 routecheck.py check --online --expect SG --save reports/after.json
python3 routecheck.py compare reports/before.json reports/after.json
```

两个 `check` 命令分别在网络变动前和变动后运行。`--expect SG` 可换成你的期望地区，省略时只记录实测值。对比会显示变化的字段，空的 `changes` 表示所记录的字段一致。

打开 [DNS 测试](https://browserleaks.com/dns) 和 [WebRTC 测试](https://browserleaks.com/webrtc) 后，可用 `--browser-ip`、`--webrtc-ip` 和 `--dns-region` 把该轮结果录入同一份报告。多个 WebRTC 公网候选或 DNS 地区可重复传参。这些字段标为用户实测，留空会显示未测。

## 支持哪些代理软件

| 你使用的环境 | 目前能检查什么 |
|---|---|
| macOS，使用任意代理客户端或 VPN | 系统代理状态、终端公网出口，以及录入后的浏览器结果对比 |
| Windows，使用任意代理客户端或 VPN | 当前用户代理设置、WinHTTP 默认代理、终端公网出口，以及录入后的浏览器结果对比。Windows 真机验证待完成 |
| macOS / Windows，使用 Mihomo | 通过已有的本机 HTTP 接口加查 TUN、当前节点和指定域名的分流。macOS 也支持已有的 Unix socket |
| 使用 Surge、Xray 或 sing-box 等其他接口 | 在受支持的系统上可用基础检查。读取客户端节点和规则需要对应适配 |
| Linux、iOS、Android | 暂无本机采集。已有 JSON 报告可以在能运行 Python 的系统上比较 |

代理软件名称和实际内核可能不同。比如 v2rayN 支持多种核心。Mihomo 专项检查取决于当前核心和已有本机接口。已在 macOS 的 Clash Verge Rev 上实测。 [Mihomo API](https://wiki.metacubex.one/en/api/) · [v2rayN 核心说明](https://github.com/2dust/v2rayN/wiki/Release-files-introduction)

### 选用 Mihomo 专项检查

代理组默认读取 `PROXY`，可用 `--mihomo-group` 指定。只想看 TUN 和代理组时，可以省略 `--observe-domain`。任选一种已有的本机接口：

```sh
python3 routecheck.py check --mihomo-socket /path/to/mihomo.sock --observe-domain example.com
python3 routecheck.py check --mihomo-http http://127.0.0.1:9090 --observe-domain example.com
```

HTTP 仅接受 `127.0.0.1` 或 `[::1]`。使用你现有的控制端口。若接口需要密钥，用当前终端进程的环境变量 `ROUTECHECK_MIHOMO_SECRET` 提供。工具在本机请求的认证头中使用它，报告只保留检测结果。

工具只读取现有连接，未观察到指定域名时显示 `not_observed`。配置里的节点选择和某条连接实际经过的节点分别记录。接口不可用时，对应项目显示 `unknown`。

## 结果怎么看

- **系统代理**在 macOS 由 `scutil --proxy` 读取。Windows 分开显示当前用户的手动代理、PAC 和自动发现开关，以及 WinHTTP 的传统默认代理。WinHTTP 高级配置和单个应用自己的会话设置仍需另查。使用 Mihomo 专项检查时另有 TUN 开关。 [Microsoft 当前用户代理 API](https://learn.microsoft.com/en-us/windows/win32/api/winhttp/nf-winhttp-winhttpgetieproxyconfigforcurrentuser) · [WinHTTP 默认代理 API](https://learn.microsoft.com/en-us/windows/win32/api/winhttp/nf-winhttp-winhttpgetdefaultproxyconfiguration)
- **终端 IPv4 / IPv6**在 `--online` 时分别请求 Cloudflare。探测绕过 curl 配置文件和环境变量代理，观察终端在当前路由下的出口。若客户端只代理部分应用，浏览器的结果可能和终端不同。Cloudflare 会看到测试请求的出口地址。IPv6 请求失败记为未知。
- **同一轮出口对比**分别对照浏览器与终端、浏览器与 WebRTC。仅对照同地址族的数据，其他地址族的候选另行列出。地址不同是进一步排查的线索。DNS 解析器地区按测试来源原样记录。
- **报告**只保存在你指定的位置，也可输出到终端。分享前留意其中的公网 IP、节点名和观察域名。建议把个人报告保存在自己账号可访问的目录，例如已忽略的 `reports/`。

### v0.2 摘要与脱敏

```sh
python3 routecheck.py check --online --expect SG --summary
python3 routecheck.py check --online --expect SG --summary --redact --save reports/share.json
python3 routecheck.py compare reports/before.json reports/after.json --summary --redact
```

- `--summary` 在终端显示状态、出口地区和对比结果。和 `check --save` 一起使用时，文件仍为 JSON。
- `--redact` 隐藏报告里的 IP、代理组名、节点名和观察域名，保留地区、状态、规则类型和同轮地址对比结果。终端输出和保存的 JSON 都会应用脱敏。
- 要分享两轮差异，先用原始报告做 `compare`，再用 `--redact` 隐藏输出中的敏感值。已经脱敏的文件无法再比较被隐藏的原始值。
- 原有命令默认输出原有 JSON，报告版本仍为 1。

## 测试

```sh
python3 -B -m unittest -v
```

GitHub Actions 在 macOS 和 Windows 上运行单元测试，在 Ubuntu 上另用真实 Docker 容器运行模拟 CLI。

本机有 Docker 和已下载的 `python:3.12-slim` 镜像时，也可以运行
`ROUTECHECK_TEST_DOCKER=1 python3 -B -m unittest -v test_cli_container`。
该测试只运行模拟 CLI，验证容器隔离、断线退出和容器清理。

## Claude Desktop 专用启动器

启动器需要主动运行，常规 `routecheck.py check` 仍是只读巡检。启动器只针对 Claude Desktop 及其安装目录内受防火墙规则保护的辅助进程。单独运行的 Claude Code CLI、MCP 程序、浏览器和项目工具有自己的出站权限。

启动前检查防火墙，通过专用入口验证实际出口为新加坡，并通过 Mihomo 连接表确认命中指定独立节点。启动后，本地中继只向专用入口建立 HTTPS 隧道。断线、出口地区改变或防火墙检查失败时，中继关闭旧连接并拒绝新连接，然后向本次启动的进程发出正常退出请求。应用正在等待确认或无法正常退出时，出站防护继续生效。

### 准备一个专用 Mihomo 入口

需要 Python 3.9+ 和 PyYAML（仅启动器需要，`python3 -m pip install PyYAML`）。保留当前 Mihomo 控制接口在本机，选一个已经配置的新加坡**单节点**，将以下入口放在现有配置的 `listeners` 下。启动器读取正在使用的生成配置，并检查实际连接链。启动后请保持这个入口固定，切换配置前先退出应用。

```yaml
listeners:
  - name: claude-sg
    listen: 127.0.0.1
    port: 17897
    type: http
    proxy: your-singapore-node
```

中继默认监听 `127.0.0.1:17896`，用 `--relay-port` 可以修改。防火墙放行的是中继端口，Mihomo 入口用 `--upstream-port`。健康探测会通过指定节点请求 Cloudflare 的公开诊断端点。

### macOS

在 LuLu 的默认配置设好 Claude 主程序和应用包内程序的出站拦截，仅为应用包内程序放行 **127.0.0.1:17896**。启动器要求 LuLu 网络扩展开启、关闭全局本机连接及 DNS 自动放行，且不存在 Claude 的宽泛放行规则。若这些全局设置与你的其他应用冲突，先在 LuLu 评估影响。

```sh
python3 launch_claude.py --check --listener claude-sg --node your-singapore-node \
  --mihomo-config /path/to/runtime.yaml --mihomo-socket /path/to/mihomo.sock
```

用 `--check` 只核对防火墙和出口。确认通过后，自己去掉 `--check` 才会启动应用。需要密钥的本机控制接口沿用 `ROUTECHECK_MIHOMO_SECRET`。

### Windows

当前入口面向传统独立安装的 `Claude.exe`，Microsoft Store / MSIX 安装暂不支持。先退出 Claude。由用户在管理员 PowerShell 为安装目录里的程序添加专用出站阻止规则。安装或升级改变可执行文件路径后重新检查规则。Windows 防火墙规则只覆盖已扫描的安装目录内的可执行文件。

```powershell
$ClaudeExe = "$env:LOCALAPPDATA\Claude\Claude.exe"  # 换成实际路径
.\windows_guard_firewall.ps1 -App $ClaudeExe -RelayPort 17896 -Install
py -3 launch_claude.py --check --app "$ClaudeExe" --listener claude-sg --node your-singapore-node --mihomo-config "C:\path\to\runtime.yaml" --mihomo-http http://127.0.0.1:9090
```

检查通过后，在普通 PowerShell 去掉 `--check` 启动 Claude。防火墙规则会保留，连普通快捷方式启动时也适用。需要撤销时，在管理员 PowerShell 用 `Get-NetFirewallRule -Name 'ClaudeRouteCheck-*' | Remove-NetFirewallRule` 移除这组规则，再正常使用原入口。

启动器测试使用回环模拟代理和模拟进程，覆盖启动拒绝、拒绝直连链、丢失上游时新旧连接关闭及退出顺序。自动测试不启动 Claude，也不修改主机防火墙。

## Claude Code CLI 专用启动器

`launch_cli.py` 在本机 Docker 的 Linux 容器里运行 CLI。容器使用 `--network none`，只有回环接口，CLI、shell 和 MCP 子进程都无法直接连接外网。容器的回环代理通过 Docker 的输入输出流接到宿主机中继，复用 Desktop 的新加坡专用节点校验。失联时先关闭隧道，再给 CLI 发送退出信号，最后停止本次容器。Docker Desktop 应切换到 Linux 容器模式。 [Docker 无网络模式](https://docs.docker.com/engine/network/drivers/none/) · [Claude Code 网络配置](https://code.claude.com/docs/en/network-config#proxy-configuration)

先用 `Dockerfile.cli` 构建信任的本地镜像，把 `x.y.z` 换成你要安装的 Claude Code 版本。镜像构建需要访问软件仓库，正式启动时只使用现有镜像。

```sh
docker build -f Dockerfile.cli --build-arg CLAUDE_CODE_VERSION=x.y.z -t routecheck-cli:local .
python3 launch_cli.py --check --listener claude-sg --node your-singapore-node --mihomo-config /path/to/runtime.yaml --mihomo-http http://127.0.0.1:9090
```

检查通过后，自己去掉 `--check` 再运行。推荐使用 Claude Console API Key，通过当前终端的 `ANTHROPIC_API_KEY` 传给容器。启动器不会读取或复制宿主机的 Claude 登录数据，也不会替你打开浏览器。宿主机的登录网页连接由浏览器及其网络设置单独管理。

- `--workspace /path/to/project` 显式挂载项目，默认只读。需要编辑才加 `--write-workspace`。只挂载你打算让 Claude 访问的项目目录。
- `--state-volume routecheck-claude-state` 把 CLI 状态保留在专用 Docker 卷里。省略时容器退出后清除临时状态。
- 在命令末尾加 `--`，再传 Claude Code 参数，例如 `-- --version`。Windows 可用 `py -3` 替代 `python3`。
- 两个启动器可以复用同一个 Mihomo 专用入口。CLI 使用临时宿主机中继端口，不占用 Desktop 的固定端口。

### 共用域名清单

运行 `python3 claude_domains.py` 查看两类启动器共用的清单。默认包括 Anthropic API、Claude 登录与 SSO、下载更新、MCP 和 Claude 自家的内容域名。第三方域名按需启用。 [Claude Code 官方网络清单](https://code.claude.com/docs/en/network-config#network-access-requirements)

| 启动选项 | 用途 |
|---|---|
| `--allow-feature browser-verification` | hCaptcha 和 Cloudflare 验证域名，适用于实际经过该中继的流量 |
| `--allow-feature github` | GitHub HTTPS、API 和 Raw 内容 |
| `--allow-feature plugins` | npm 和插件元数据相关的 Google Cloud Storage |

可重复传入 `--allow-feature`。中继只接受清单内的 HTTPS CONNECT，第三方登录页、外部 MCP 服务及任意 Git 仓库需要各自的授权和网络配置。

### 共用本地配置

把 [profiles/example.json](profiles/example.json) 复制成 `profiles/my.local.json`，填入运行中的 Mihomo 生成配置、专用入口和单节点名称。Unix socket 和本机 HTTP 控制接口二选一。相对路径以 JSON 文件所在目录为准。

```sh
python3 launch_claude.py --profile profiles/my.local.json --check
python3 launch_cli.py --profile profiles/my.local.json --check
```

Windows 的桌面版仍需传入自己的 `--app` 路径。单次运行可用原有命令行参数覆盖配置，其中 `--allow-feature` 会替换配置里的域名组。Git 忽略 `profiles/*.local.json`。控制接口密钥仍只从 `ROUTECHECK_MIHOMO_SECRET` 读取，请勿写入配置文件。

## Claude 网页版一键配置（macOS / Windows）

需要 Python 3.9+、已安装的 Chrome 或 Firefox、Mihomo（可使用 Clash Verge Rev 自带的内核）和含节点的 Mihomo YAML。首次安装 PyYAML。

| 平台 | 安装依赖 | 运行向导 |
| --- | --- | --- |
| macOS | `python3 -m pip install PyYAML` | 双击 [Setup Web.command](Setup%20Web.command)，或运行 `python3 setup_web.py` |
| Windows | `py -3 -m pip install PyYAML` | 双击 [Setup Web.cmd](Setup%20Web.cmd)，或运行 `py -3 setup_web.py` |

1. 下载仓库并解压到准备长期保留的文件夹。从该文件夹启动向导。
2. 选择 Chrome 或 Firefox，再选自己的一个节点。向导会查找 Clash Verge Rev 的生成配置和 Mihomo 内核。找不到时，按提示输入路径，也可以用 `--config "你的节点.yaml" --mihomo "你的 Mihomo 可执行文件"` 指定。节点必须写在 YAML 的 `proxies` 里。使用订阅提供器时，可指定已经下载、包含 `proxies` 的提供器 YAML。向导只显示可独立使用的单节点。
3. 等测试确认出口后，双击桌面的 **RouteCheck Claude - Chrome** 或 **RouteCheck Claude - Firefox**。快捷方式会先验证节点和出口，再打开 Claude。向导本身只访问 Cloudflare 诊断地址。以后换节点，关闭专用浏览器后重跑向导。

专用浏览器有独立配置档。每次启动都会从原 YAML 读取选中的节点，启动一个只监听本机的独立 Mihomo 进程。现有客户端的分流、系统代理和常用浏览器设置无需调整。节点失联、连接链不符或出口地区变化时，中继会关掉旧连接并拒绝新连接。这个保护范围是专用浏览器的网页流量。

### 可选步骤：清理旧 Claude 数据

装过 Claude 或 Claude Code 时，交互式向导会先列出实际找到的路径。也可单独运行 `python3 setup_web.py --review-claude-data`，Windows 用 `py -3`。

- **macOS** 会检查 Claude 的应用支持目录，以及对应缓存、偏好和窗口恢复数据。
- **Windows** 会检查 `%APPDATA%\Claude` 的本地应用数据。
- **两端** 都会检查用户目录下的 `.claude/` 和 `.claude.json`，这里可能有 CLI 设置、历史和会话。

- **系统凭据** 会列出已识别的 macOS 钥匙串项目（如 `Claude Safe Storage`、`Claude Code-credentials`）或 Windows 凭据管理器中的已知 Claude 通用项目。预览只显示服务名称和钥匙串名称。应用版本或自定义配置可能使用其他名称，请在系统凭据界面手动核对。
- **最近文档记录** 会列出 macOS 的 Claude 专属最近文档列表，或 Windows 最近项目中能明确归属 Claude 的快捷方式。Windows 的共享跳转列表、系统通用历史和文档本体留给系统和用户管理。

**默认只预览，下面三项分别确认。** 请先退出 Claude Desktop 和 Claude Code。

| 项目 | 确认方式 | 影响 |
| --- | --- | --- |
| 本地数据 | `BACKUP` | 移到备份目录。可能需要重新登录、重置本地设置，未同步的历史可能暂时不可用。 |
| 最近文档记录 | `RECENT` | 把列出的记录文件移到独立备份目录。 |
| 系统凭据 | `DELETE 1`（换成所选项目编号） | 仅删除所选凭据。无法从备份恢复，可能需要重新登录。 |

直接回车跳过对应项目。文件备份的 `restore.json` 记录原路径。恢复前先退出 Claude。若原路径已生成新数据，先保存新数据，再把备份移回。备份可能包含隐私数据，请保存在本机。

### 网页版手动配置（Chrome / Firefox）

在 Mihomo 建立仅监听 `127.0.0.1` 的 HTTP 入口，`proxy` 指向一个新加坡节点。以下为示例，节点名按本机配置填写。

```yaml
listeners:
  - name: claude-web-sg
    type: http
    listen: 127.0.0.1
    port: 17898
    proxy: YOUR_SINGAPORE_NODE
```

从示例配置复制一份 `profiles/web.local.json`，填上相同的 `node`、`listener`、`upstream_port`，以及本机生成配置路径和控制接口。

```sh
python3 launch_web.py --browser chrome --profile profiles/web.local.json --check
python3 launch_web.py --browser chrome --profile profiles/web.local.json --install-shortcut --open-claude
python3 launch_web.py --browser firefox --profile profiles/web.local.json
```

第二条命令只生成桌面快捷方式。双击后，启动器先用 Cloudflare 诊断流量验证指定节点及新加坡出口，然后打开 Claude。省略 `--open-claude` 时打开空白页。Firefox 也支持生成快捷方式。若登录遇到第三方验证，给该启动命令加 `--allow-feature browser-verification`，或在本地配置的 `allow_feature` 中启用它。

两个浏览器各用独立配置档，经回环中继访问允许的 HTTPS 域名。上游异常时，中继关闭已有连接并拒绝新连接，随后请求专用浏览器退出。普通浏览器窗口和系统代理设置照常使用。浏览器参数约束专用浏览器的网页流量，系统级防火墙需要另行配置。


## 项目参考

- [CheckCC](https://github.com/yacuo/check-cc) 把浏览器环境拆成可以单独解释的检测项。
- [MetaCubeXD](https://github.com/MetaCubeX/metacubexd) 展示实际连接使用的规则和代理链。
- [WebRTC Samples · Trickle ICE](https://github.com/webrtc/samples/tree/gh-pages/src/content/peerconnection/trickle-ice) 展示候选地址及收集是否结束。
- [macvk/dnsleaktest](https://github.com/macvk/dnsleaktest) 展示如何观测实际发出 DNS 查询的解析器。
- [Cloudflare Trace 说明](https://developers.cloudflare.com/fundamentals/reference/cdn-cgi-endpoint/) 说明诊断端点的用途。
- [Anthropic Dev Container](https://github.com/anthropics/claude-code/tree/main/.devcontainer) 参考非管理员用户、独立工作目录和明确限定出站流量的做法。
- [Anthropic 沙箱说明](https://www.anthropic.com/research/claude-code-sandboxing) 说明为何要分别约束能访问的文件和网络。RouteCheck 的 CLI 使用无网络容器和宿主机代理，容器里无需管理网络的权限。

本项目使用 MIT 许可。代码独立实现。

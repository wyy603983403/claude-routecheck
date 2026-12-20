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

GitHub Actions 工作流配置了 macOS 和 Windows 测试，覆盖本机基础采集以及模拟控制接口。

## 项目参考

- [CheckCC](https://github.com/yacuo/check-cc) 把浏览器环境拆成可以单独解释的检测项。
- [MetaCubeXD](https://github.com/MetaCubeX/metacubexd) 展示实际连接使用的规则和代理链。
- [WebRTC Samples · Trickle ICE](https://github.com/webrtc/samples/tree/gh-pages/src/content/peerconnection/trickle-ice) 展示候选地址及收集是否结束。
- [macvk/dnsleaktest](https://github.com/macvk/dnsleaktest) 展示如何观测实际发出 DNS 查询的解析器。
- [Cloudflare Trace 说明](https://developers.cloudflare.com/fundamentals/reference/cdn-cgi-endpoint/) 说明诊断端点的用途。

本项目使用 MIT 许可。代码独立实现。

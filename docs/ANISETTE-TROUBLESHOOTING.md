# Anisette / 登录失败排查手册

这份文档只记一件事：**SideStore 登录（或续签）失败时，怎么在几分钟内判断属于哪一类，而不是重新试错一轮。**

历史代价：为了同一个「数据格式不对」的提示，改了 5 个 commit 才收敛（`9f2253db` → `274b6bcc` → `0b40035a` → `11914a9f` → `4b334dfb`）。中间两次是试错，其中一次还引入了新的 `-22410`。**读完这份，下次不用再走这条路。**

---

## 一、先分清：这到底是哪一层在拒你

Apple 的登录链路有三道门，报错长得完全不一样。**先定位层，再动手**，否则改的东西根本不在失败的那一层。

| 层 | 挡在哪里 | 典型表现 | 是不是你的代码问题 |
|---|---|---|---|
| 边缘层 | 请求头身份串 | HTTP 503 + HTML 网页；App 转述成「数据格式不对」 | 是（客户端填错家族） |
| Provisioning 层 | 建立身份时 | `finishMachineProvisioning` HTTP 401 | 否（服务器/身份不匹配） |
| 后置身份层 | 账号被接受之后 | `-80043` / `-80044` / `-80045` / `-22410` / `-23782` | 部分（配对失效） |

关键点：`-80043` 这类错误发生在**账号校验之前**。用一个不存在的账号去试，同样会得到 `-80043`——所以它不代表密码错。

### 报错对照表

| 你看到的 | 实际含义 | 该查什么 |
|---|---|---|
| `The data couldn't be read because it isn't in the correct format` | App 把 HTML 当 plist 解析（代码 3840） | 身份串家族 |
| `GrandSlam returned HTTP 503` + `<html>` | 边缘层拒身份串（新版会直接这么说） | 身份串家族（当天还可能间歇性 503） |
| `HTTP 200 with an empty body` | 请求体结构不对 | `Header`/`Request` 包裹层 |
| `-80043` / `-80044` / `-80045` | Apple 拒这套 anisette 身份 | 换服务器 |
| `-22410` / `-23782` | adi.pb 与当前身份不配对 | 清 adi.pb 重来 |
| **`-20209`** | **账号被 Apple 以安全原因锁定** | **停止重试，去 iforgot.apple.com 解锁** |
| `-36607` | 业务层拒绝这次登录（与 anisette 相关） | 换服务器（新版已纳入自动轮换） |
| 网络错误 / 超时 | 没走到解析 | 代理、服务器可达性 |

> `-20209` 与 503 不是一类：503 是网关拒绝（请求没进业务层），`-20209` 是账号状态被锁。
> 同一时段「一台 503、一台 -20209」并不矛盾——503 的那台是边缘层拒，-20209 的那台反而走到了账号校验。
> **出现 -20209 后立刻停止登录尝试**：继续点只会延长锁定，甚至从临时锁变永久限制。

---

## 二、身份串到底被什么规则卡住（实测矩阵）

截至 2026-11-25 的实测结论。判据是 **响应体里有没有 `<key>Response</key>`**，不是 HTTP 200——只看 200 会被空 body 骗。

| 身份串里的系统字段 | 边缘层结果 |
|---|---|
| `<macOS;12.0>` 及更新（14 / 15 / 16 / 26.6） | 失败（503） |
| `<macOS;10.15` / `11.0` / `11.7` | 通过 |
| `<Mac OS X;任意版本>` | 边缘层通过，之后可能撞 `-22410` |
| `<iPhone OS;17.5` / `18.5` / `26.0` | 通过 |
| `<Android;14>` | 失败 |
| 含 `com.apple.dt.Xcode/…` | 失败 |

已排除的干扰因素：
- **机型无关**：`iMac21,1` / `Mac14,2` / `MacBookPro15,1` 结果一致
- **User-Agent 无关**：`akd/1.0 CFNetwork/808.1.4`、Xcode UA、iOS UA 对同一身份串判定完全一致
- **不是限流**：交替测试 mac26 → 503 / mac11 → 200 严格交替

> 结论一句话：**看家族，不看版本号。** 家族写错，版本再新也没用；家族写对，版本老也能过。

### 2026-12-21 更新：两个新观察

1. **间歇性 503**：同一串反复请求，现在会偶发 503（如 `new.ani` 的 10 次里 2 次 503）。
   以前是稳定 200。判断时要看**多次采样的比例**，不要一次 503 就下结论。
2. **`mac-ani.jkcoxson.com` 的声明已变**：从 `<MacBookPro13,3> <Mac OS X;10.12.6>` 变成
   `<Mac15,7> <macOS;27.0;26A5378j>` —— 又回到了被拦的 `macOS;` 家族，边缘层实测 503。
   服务器列表里的身份会变，**每次恢复前都要重测**，不能沿用旧结论。
3. **`-36607` 是业务层错误，不是边缘层 503**：它出现在密码之后的应答里，属于「苹果拒绝这次登录」。
   历史 issue（SideStore#345 / #199）指向 anisette 服务器；处理方式和 -80043 一样——换服务器。
   但旧代码的自动切换列表里**没有** -36607，所以会直接卡死。已在
   `AuthenticationOperation.isAnisetteRejection` 里补上。

---

## 三、动手之前先跑探测（不要猜）

### 1. 边缘层：只验身份串，不碰密码

```
python scripts/anisette/probe_edge.py
```

不消耗密码尝试次数，可直接循环跑。判定：`EDGE-OK` / `EDGE-503`。

### 2. 全矩阵：身份串 × User-Agent，并列出各服务器发的是什么

```
python scripts/anisette/probe_matrix.py
```

用来回答「是不是 UA 的锅」和「这台服务器给我的是哪个家族」。

### 3. 全链路：provisioning + get_headers + 真实判定

```
python scripts/anisette/probe_v3.py <served|family|third> [服务器名过滤]
```

- `served` = 服务器原样（这条必须能失败，否则测试没意义）
- `family` = 只修 `<macOS;`（等于 `11914a9f`）
- `third` = 再修 Xcode 标识符（等于 `4b334dfb`）

**单次结果不能作结论。** 实测里同一模式会偶发 `{"result":"Timeout"}`，这是噪声，不是结论。**每个模式连跑 3 次看分布。**

### 4. 改完代码：验证 + 反向注入

```
python scripts/anisette/check_client_info.py   # 结构 + 从源码提取字面量驱动 13 条向量
python scripts/anisette/check_injection.py     # 三种变异必须全部被检出，再字节级还原
```

`check_client_info.py` 的字面量是**从 Swift 源码里抓出来的**，不是手抄副本——所以改坏源码常量，测试会红。这点很重要：本地「照抄一份逻辑」的镜像验证，对真实实现零约束力。

---

## 四、已知的服务器现状（2026-11-25 实测）

| 服务器 | 发给客户端的身份 | 能不能用 |
|---|---|---|
| `new.ani.sidestore.io` | Mac + akd | 能，全链路通 |
| `mac-ani.jkcoxson.com` / `ani.jkcoxson.com` | Mac + akd | 能，全链路通 |
| `ani.iloader.app` / `ani2.stikstore.app` | Mac + akd | 能，全链路通 |
| `ani.idevicehacked.com` | Mac + akd | 边缘层通 |
| `ani.sidestore.zip` / `.xyz` / `ani.npeg.us` / `ani.xu30.top` | Mac + **Xcode** | 边缘层必挂 |
| `ani.jaydenha.uk` | Mac + Xcode | 边缘层挂 + provisioning 稳定 401，**别用** |
| `ani.sidestore.io`（旧默认） | — | 当时 500/502，已不再是默认 |

`ani.jaydenha.uk` 值得单独记一笔：它的 provisioning 在 `finishMachineProvisioning` **稳定 401，与身份串无关**（三种模式都失败过）。它既过不了边缘层，也过不了 provisioning，属于双重坏的服务器。

---

## 五、代码里现在是怎么处理的（别再退回写死）

历史教训：前三次 commit 都在**把身份串写死在代码里**，所以每次苹果或服务器一变，就得再改代码、重新打包。

现在（`4b334dfb` 起）的逻辑是**跟着服务器走**：

1. 服务器声明什么身份，就用什么身份，不覆盖
2. 只改写被拒的那两段：`<macOS;` → `<Mac OS X;`，`(com.apple.dt.…)` → `(com.apple.akd/1.0)`
3. 机型和系统版本**原样保留**——因为 adi.pb 是绑在整串上的
4. 被 Apple 以身份类错误拒掉时，自动换下一台服务器重试，最多 6 次
5. 记下 adi.pb 是哪台服务器生成的，换服务器就作废重来

**为什么不能换整串**：Apple 把 provisioning 时生成的 adi.pb 绑定到当时那整个字符串。你凭空造一个组合，provisioning 那步就会 401——这正是 `-80043` 那条弯路。

---

## 六、下次登录失败，按这个顺序查

准备：
- Apple ID 邮箱 + 密码（可能还要 2FA）
- 当前版本号（形如 `0.6.3-nightly.2026.11.25.48+4b334dfb`）
- `Settings → View Logs` 里的 `Anisette URL` 和 `Client-Info` 两行

步骤：
1. 报错是「格式不对 / 503」还是别的？——是，就往身份串查；不是，跳到步骤 4
2. `Client-Info` 里有没有 `macOS;` 或 `com.apple.dt.Xcode`？有 → 就是这一类
3. 切到 `SideStore (New)` 再试一次，排除服务器因素
4. 报 `-80043` 类 → 换服务器；报 `-22410` 类 → 清 adi.pb 重来
5. 都排除还不行 → 跑 `probe_v3.py` 看是哪一层断的

续签额外注意：
- **续签前别切服务器**，adi.pb 与服务器绑定，切了要重走 provisioning
- 能登录不保证能续签；但**续签成功反过来证明整条链都通**
- 留足时间，provisioning 加签名是最慢的一段

---

## 七、验证环境必须保真（本机特有，踩过）

- 本机所有出站 HTTPS 被中间人拦截：`gsa.apple.com` 会报 `self-signed certificate in certificate chain`。`env -u` 无效——Windows 上 urllib 从**注册表**读代理。
- 怎么确认拦截是透传：跑完整 provisioning（`spim` → `cpim` → `ptm/tk`）。**能拿到 `startProv` 成功 + `endProv` 的 Apple 真响应（哪怕是 401），就证明是透传**，此时边缘层的 503/200 判定可信。伪造的桩件无法完成这个交换。
- 下载 GitHub artifact 要走本地代理；调 GitHub API 必须 `--noproxy '*'`。混用即 HTTP 000。
- 本机代理会中途失效（连 `example.com` 都 000），下载脚本要带重试。

---

## 八、验收时别踩的两个坑

1. **字符串可能不在主二进制里。** `https://new.ani.sidestore.io` 只在 `Frameworks/AltStoreCore.framework/AltStoreCore`；AltSign 也是**静态链接进 AltStoreCore**，不在主可执行文件。只扫主二进制会误判「改动没编进去」。

2. **短字符串不会以 ASCII 形式出现。** Swift 的 small-string optimization 会把 ≤15 字节的字面量内联进指针。证据：`11914a9f` 确实用了 `<macOS;` / `<Mac OS X;` / `iPhone OS;18.5`，但这三个串在它的二进制里**同样 count=0**。

   所以判据要选**超过 15 字节**的串。可靠的那条是 `(com.apple.akd/1.0)`（18 字节）：`11914a9f` count=**0** → `4b334dfb` count=**1**，这就是新替换串确实进了二进制的证据。

   符号表也被剥离了（`normalizeClientIdentifier` 等均 count=0），**不能用符号做判据**。

---

## 九、一句话总结

以前是「猜一个苹果不拦的身份串写死进去」，所以苹果一变就得重来。
现在是「服务器说什么就用什么，只把被拦的那两段改掉」。
**下次再出问题，先跑探测脚本定位是哪一层，不要先改代码。**

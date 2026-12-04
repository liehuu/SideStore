# scripts/anisette

登录 / anisette 失败时的探测与验证工具。**先读 `docs/ANISETTE-TROUBLESHOOTING.md`**，这里只说明每个脚本干什么、什么时候用。

| 脚本 | 用途 | 会消耗真账号吗 |
|---|---|---|
| `probe_edge.py` | 只验边缘层：身份串是否被 503 拒。不碰密码 | 否，用不存在的账号 |
| `probe_matrix.py` | 身份串 × User-Agent 全矩阵；并列出各服务器发的是什么 | 否 |
| `probe_v3.py` | 全链路：lookup → WebSocket provisioning → get_headers → 真实判定 | 否，用不存在的账号 |
| `check_client_info.py` | 改完代码后的结构检查 + 13 条算法向量（字面量从 Swift 源码提取） | 否，纯本地 |
| `check_injection.py` | 反向注入：三种变异必须被检出，然后字节级还原 | 否，纯本地 |
| `ci_watch.py` | 轮询某个 commit 的 CI 结果，区分「没出 job」与「构建失败」 | 否 |

## 快速上手

```bash
# 1. 先定位是哪一层在拒
python probe_edge.py

# 2. 看某台服务器给的是什么身份
python probe_matrix.py

# 3. 全链路验证（每个模式连跑 3 次，Timeout 是噪声不是结论）
python probe_v3.py third "SideStore (New)"

# 4. 改完代码后
python check_client_info.py && python check_injection.py
```

## 两个前提

- `probe_v3.py` 需要 `_apple_chain.pem`（本机中间人证书链）和 `servers.json`（服务器列表）。前者放在仓库根目录或本目录均可，脚本会自动找；后者同目录优先。
- `probe_v3.py` 依赖 `srp` 和 `websocket-client`。如果 venv 的 `python.exe` 不在了，用 base python 加 `PYTHONPATH=<venv>/Lib/site-packages` 跑。

## 判据提醒

- 边缘层：看响应体里有没有 `<key>Response</key>`，**不是**看 HTTP 200。空 body 会被 200 骗。
- 二进制验收：短字符串（≤15 字节）会被 Swift 内联，不以 ASCII 出现；要选长串做判据，且注意字符串可能在 `AltStoreCore.framework` 而不是主二进制。

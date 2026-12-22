//
//  NBAnisetteClient.swift
//  SideStore
//
//  NB全能助手 anisette 直连客户端
//
//  从 NB 的 /nb/app 接口取 anisette 数据，不需要任何中转服务器。
//  协议来源：逆向 XNZS 3.9.1 (com.nbmaster.app)
//
//  密钥构造（从二进制还原）：
//      base64decode("UmZnOVRHVXNVcld5M01QVA==") = "Rfg9TGUsUrWy3MPT"
//      把 "T" 替换成 "i"                        = "Rfg9iGUsUrWy3MPi"
//      末尾拼接 "nbsigner"                      = "Rfg9iGUsUrWy3MPinbsigner"
//      MD5 得到 32 位小写 hex                   = 5cd8b43a5f01927b063ad3f8efc1658d
//      key = 前 16 个 hex 字符（当 ASCII 用）
//      iv  = 后 16 个 hex 字符（当 ASCII 用）
//  算法 AES-128-CBC / PKCS7
//
//  请求体额外混淆：hex 里的 'E' 全部替换成 '-'，服务端会还原。
//

import Foundation
import CommonCrypto

public final class NBAnisetteClient {

    public static let shared = NBAnisetteClient()

    /// NB 后端的 anisette 服务器索引，对应服务端 loginServers 列表。
    public enum ServerIndex: Int, CaseIterable {
        case sideStoreNew        = 0
        case jkcoxson            = 1
        case jkcoxsonWindowsADI  = 2
        case iLoader             = 3
        case stikStore           = 4
        case stikStore2          = 5
        case lillq               = 6
        case sideStore1215       = 7
        case sideStoreApp1215    = 8
        case sideStoreZip1215    = 9
        case sideStoreXyz1215    = 10
        case nythepegasus1215    = 11
        case stex1215            = 12
        case idhServer1215       = 13
        case pythonplayer1215    = 14
        case jayden1215          = 15
        case ethxnOmnisette1215  = 16
        case uwucloud1215        = 17

        public var displayName: String {
            switch self {
            case .sideStoreNew:       return "NB · SideStore (New)"
            case .jkcoxson:           return "NB · jkcoxson"
            case .jkcoxsonWindowsADI: return "NB · jkcoxson (Windows ADI)"
            case .iLoader:            return "NB · iLoader"
            case .stikStore:          return "NB · StikStore"
            case .stikStore2:         return "NB · StikStore 2"
            case .lillq:              return "NB · lillq"
            case .sideStore1215:      return "NB · SideStore (2026-12-15)"
            case .sideStoreApp1215:   return "NB · SideStore .app"
            case .sideStoreZip1215:   return "NB · SideStore .zip"
            case .sideStoreXyz1215:   return "NB · SideStore .xyz"
            case .nythepegasus1215:   return "NB · nythepegasus"
            case .stex1215:           return "NB · SteX"
            case .idhServer1215:      return "NB · iDH Server"
            case .pythonplayer1215:   return "NB · pythonplayer123"
            case .jayden1215:         return "NB · Jayden's Server"
            case .ethxnOmnisette1215: return "NB · ethxn's omnisette"
            case .uwucloud1215:       return "NB · uwucloud"
            }
        }
    }

    // MARK: - 协议常量

    private static let endpoint = URL(string: "http://nbtool8.com:9527/nb/app")!
    private static let appBundleID = "com.nbmaster.app"
    private static let appVersion = "3.9.1"
    private static let build = "1"

    /// NB 的 anisette 服务器索引。3 = iLoader（实测稳定）。
    public var serverIndex: Int = 3

    /// 选中服务器的名字（NB 返回的原始名），用于检测编号漂移。
    /// 存下来是为了在 NB 重排列表后判断 "nb://3" 是否还是原来那台。
    public static let selectedNameDefaultsKey = "NBAnisetteClient.selectedServerName"
    public static let serverNameMapDefaultsKey = "NBAnisetteClient.serverNameMap"

    /// 设备 UDID。NB 不校验真伪，但 X-Mme-Device-Id 由它派生，
    /// 所以必须固定，不能每次随机，否则 Apple 会话会因 machineID 变化失效。
    public var udid: String = ""

    private init() {}

    // MARK: - 密钥

    private static let aesKey: [UInt8] = {
        let seed = "Rfg9iGUsUrWy3MPinbsigner"
        let digest = NBAnisetteClient.md5(Array(seed.utf8))
        let hex = digest.map { String(format: "%02x", $0) }.joined()   // 32 chars
        // 取 hex 字符串的前/后 16 个字符，按其 ASCII 字节当 key / iv
        let keyHex = String(hex.prefix(16))
        let ivHex = String(hex.suffix(16))
        return Array(keyHex.utf8)
    }()

    private static let aesIV: [UInt8] = {
        let seed = "Rfg9iGUsUrWy3MPinbsigner"
        let digest = NBAnisetteClient.md5(Array(seed.utf8))
        let hex = digest.map { String(format: "%02x", $0) }.joined()
        let ivHex = String(hex.suffix(16))
        return Array(ivHex.utf8)
    }()

    // MARK: - 对外接口

    public typealias Completion = (Result<[String: String], Error>) -> Void

    /// 给 NB 的 /nb/app 发一个加密请求，返回解密后的整个 envelope（code/data/msg）。
    /// 所有 NB 方法共用这一段：加密请求体 → E→- 混淆 → POST → base64 解 → AES 解密。
    private func post(method: String, extraParams: [String: Any],
                      completion: @escaping (Result<[String: Any], Error>) -> Void) {
        guard !udid.isEmpty else {
            completion(.failure(NBAnisetteError.missingUDID))
            return
        }
        var params: [String: Any] = [
            "mainEmbedded": false,
            "udid": udid,
            "apiVersion": "1.0",
            "productType": "iPhone12,3",
            "serverIdx": String(serverIndex),
            "mainBundleID": NBAnisetteClient.appBundleID,
            "osVersion": "17.0.3",
            "deviceType": "iPhone",
            "phoneName": "iPhone",
            "lang": "zh-cn",
            "appVersion": NBAnisetteClient.appVersion,
            "build": NBAnisetteClient.build,
        ]
        for (k, v) in extraParams { params[k] = v }

        let paramsDict: [String: Any] = ["method": method, "params": params]
        guard let plaintext = try? JSONSerialization.data(withJSONObject: paramsDict, options: []) else {
            completion(.failure(NBAnisetteError.cryptoFailed))
            return
        }
        guard let cipher = try? NBAnisetteClient.aesCBCEncrypt([UInt8](plaintext)) else {
            completion(.failure(NBAnisetteError.cryptoFailed))
            return
        }
        let hexRaw = cipher.map { String(format: "%02X", $0) }.joined()

        // NB 的混淆：hex 中的 'E' 换成 '-'
        let body = hexRaw.replacingOccurrences(of: "E", with: "-")

        var request = URLRequest(url: NBAnisetteClient.endpoint)
        request.httpMethod = "POST"
        request.timeoutInterval = 30
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        request.setValue("XNZS/1 CFNetwork/1474 Darwin/23.0.0", forHTTPHeaderField: "User-Agent")
        request.setValue("*/*", forHTTPHeaderField: "Accept")
        request.setValue("zh-CN,zh-Hans;q=0.9", forHTTPHeaderField: "Accept-Language")
        request.httpBody = body.data(using: .utf8)

        URLSession.shared.dataTask(with: request) { data, _, error in
            if let error = error {
                completion(.failure(error))
                return
            }
            guard let data = data else {
                completion(.failure(NBAnisetteError.emptyResponse))
                return
            }
            // 响应是 base64(AES 密文)
            let trimmed = String(data: data, encoding: .utf8)?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            guard let cipherBytes = Data(base64Encoded: trimmed) else {
                completion(.failure(NBAnisetteError.badBase64))
                return
            }
            guard let plain = try? NBAnisetteClient.aesCBCDecrypt(cipherBytes),
                  let envelope = try? JSONSerialization.jsonObject(with: plain) as? [String: Any] else {
                completion(.failure(NBAnisetteError.cryptoFailed))
                return
            }
            guard (envelope["code"] as? Int) == 0 else {
                let code = envelope["code"] as? Int ?? -1
                let msg = envelope["msg"] as? String ?? ""
                completion(.failure(NBAnisetteError.serverRejected(code: code, message: msg)))
                return
            }
            completion(.success(envelope))
        }.resume()
    }

    /// 从 NB 配置接口实时拉取服务器名单（下标即 serverIdx）。
    /// 拉不到时返回 nil，调用方回退到内置列表。
    public func fetchLoginServers(completion: @escaping (Result<[String], Error>) -> Void) {
        post(method: "nb9527_config", extraParams: [:]) { result in
            switch result {
            case .failure(let e):
                completion(.failure(e))
            case .success(let envelope):
                var data = envelope["data"]
                if let str = data as? String, let d = str.data(using: .utf8),
                   let decoded = try? JSONSerialization.jsonObject(with: d) {
                    data = decoded
                }
                guard let dict = data as? [String: Any],
                      let list = dict["loginServers"] as? [String] else {
                    completion(.failure(NBAnisetteError.noServers))
                    return
                }
                completion(.success(list))
            }
        }
    }

    /// 供服务器列表页使用的异步封装：优先实时拉 NB 的 loginServers，
    /// 失败则回退到内置的 ServerIndex 枚举（保证离线可用）。
    func serverListEntries() async -> [Server] {
        udid = NBAnisetteClient.stableUDID()
        let live: [String]? = await withCheckedContinuation { cont in
            fetchLoginServers { result in
                switch result {
                case .success(let names) where !names.isEmpty:
                    cont.resume(returning: names)
                default:
                    cont.resume(returning: nil)
                }
            }
        }
        if let live = live {
            // 记下这次 live 列表，供续签时检测编号漂移
            NBAnisetteClient.saveServerNameMap(live)
            return live.enumerated().map { Server(name: displayName(for: $0.element),
                                                   address: "nb://\($0.offset)") }
        }
        return ServerIndex.allCases.map { Server(name: $0.displayName, address: "nb://\($0.rawValue)") }
    }

    // MARK: - 服务器名字映射（检测编号漂移）

    /// 保存 NB 的 loginServers 名单，下标即 serverIdx。
    static func saveServerNameMap(_ names: [String]) {
        UserDefaults.standard.set(names, forKey: NBAnisetteClient.serverNameMapDefaultsKey)
    }

    /// 上次拿到的名字映射。空数组表示还没缓存过。
    static func serverNameMap() -> [String] {
        UserDefaults.standard.stringArray(forKey: NBAnisetteClient.serverNameMapDefaultsKey) ?? []
    }

    /// 记下选中的 nb://N 对应哪台 NB 服务器（按名字），续签时检测编号漂移。
    /// 列表页传进来的是显示名（带 "NB · " 前缀），这里统一剥掉，
    /// 与 loginServers 里的原始名对齐。
    static func rememberSelection(name: String, index: Int) {
        var n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if n.hasPrefix("NB · ") { n.removeFirst(5) }
        UserDefaults.standard.set(n, forKey: selectedNameDefaultsKey)
        UserDefaults.standard.set(index, forKey: "NBAnisetteClient.selectedServerIndex")
    }

    static func selectedServerIndex() -> Int? {
        let v = UserDefaults.standard.object(forKey: "NBAnisetteClient.selectedServerIndex")
        return v as? Int
    }

    static func selectedServerName() -> String? {
        UserDefaults.standard.string(forKey: selectedNameDefaultsKey)
    }

    /// 检查当前选中的 serverIdx 是否仍对应原来选的名字。
    /// 返回 (当前名字, 期望名字)；没记录过名字时返回 nil。
    static func driftForServerIndex(_ index: Int) -> (current: String, expected: String)? {
        let map = serverNameMap()
        guard index >= 0, index < map.count else { return nil }
        let current = map[index]
        guard let expected = selectedServerName(), !expected.isEmpty else {
            // 升级前选中的（没记过名字）：用当前映射补上基线
            UserDefaults.standard.set(current, forKey: selectedNameDefaultsKey)
            UserDefaults.standard.set(index, forKey: "NBAnisetteClient.selectedServerIndex")
            return nil
        }
        // 只比对"用户当时选中的那个下标"。如果用户之后换了别的 nb://N，
        // rememberSelection 会更新索引，这里就不该拿旧名字比较旧下标。
        if let selIndex = selectedServerIndex(), selIndex != index {
            return nil
        }
        return current == expected ? nil : (current, expected)
    }

    /// 在映射里找某个名字当前的下标。
    static func indexOfServerNamed(_ name: String) -> Int? {
        serverNameMap().firstIndex { $0 == name }
    }

    /// NB 返回的名字可能很长 / 重复，这里只做轻微规整；保持原样以便用户辨认。
    private func displayName(for raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "NB" : "NB · \(trimmed)"
    }

    /// 取一份新的 anisette 数据（SideStore V1 字段名，可直接喂给 extractAnisetteData）
    public func fetchAnisetteData(completion: @escaping Completion) {
        post(method: "nb9527_anisette", extraParams: [:]) { result in
            switch result {
            case .failure(let e):
                completion(.failure(e))
            case .success(let envelope):
                // data 有时是 JSON 字符串，有时是对象
                var inner: [String: Any]?
                if let dict = envelope["data"] as? [String: Any] {
                    inner = dict
                } else if let str = envelope["data"] as? String,
                          let d = str.data(using: .utf8),
                          let dict = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
                    inner = dict
                }
                guard let payload = inner else {
                    completion(.failure(NBAnisetteError.noPayload))
                    return
                }

                // 转成 SideStore 认识的字段名
                var out: [String: String] = [:]
                let mapping: [(String, String)] = [
                    ("X-Apple-I-MD-M",        "X-Apple-I-MD-M"),
                    ("X-Apple-I-MD",          "X-Apple-I-MD"),
                    ("X-Apple-I-MD-LU",       "X-Apple-I-MD-LU"),
                    ("X-Apple-I-MD-RINFO",    "X-Apple-I-MD-RINFO"),
                    ("X-Mme-Device-Id",       "X-Mme-Device-Id"),
                    ("X-Apple-I-SRL-NO",      "X-Apple-I-SRL-NO"),
                    ("X-MMe-Client-Info",     "X-MMe-Client-Info"),
                    ("X-Apple-Locale",        "X-Apple-Locale"),
                    ("X-Apple-I-TimeZone",    "X-Apple-I-TimeZone"),
                    ("X-Apple-I-Client-Time", "X-Apple-I-Client-Time"),
                ]
                for (src, dst) in mapping {
                    if let v = payload[src] as? String, !v.isEmpty {
                        out[dst] = v
                    }
                }
                guard out["X-Apple-I-MD"] != nil, out["X-Apple-I-MD-M"] != nil else {
                    completion(.failure(NBAnisetteError.incompletePayload))
                    return
                }
                completion(.success(out))
            }
        }
    }


    // MARK: - 加解密

    private static func aesCBCEncrypt(_ data: [UInt8]) throws -> [UInt8] {
        try crypt(data, operation: CCOperation(kCCEncrypt))
    }

    private static func aesCBCDecrypt(_ data: Data) throws -> Data {
        // CCCrypt 带 kCCOptionPKCS7Padding 时会自动去掉填充
        let out = try crypt([UInt8](data), operation: CCOperation(kCCDecrypt))
        return Data(out)
    }

    private static func crypt(_ input: [UInt8], operation: CCOperation) throws -> [UInt8] {
        var outLength = 0
        var out = [UInt8](repeating: 0, count: input.count + kCCBlockSizeAES128)
        let status = CCCrypt(
            operation,
            CCAlgorithm(kCCAlgorithmAES),
            CCOptions(kCCOptionPKCS7Padding),
            aesKey, aesKey.count,
            aesIV,
            input, input.count,
            &out, out.count,
            &outLength
        )
        guard status == kCCSuccess else {
            throw NBAnisetteError.cryptoStatus(Int(status))
        }
        return Array(out.prefix(outLength))
    }

    // MARK: - MD5

    private static func md5(_ bytes: [UInt8]) -> [UInt8] {
        var digest = [UInt8](repeating: 0, count: Int(CC_MD5_DIGEST_LENGTH))
        CC_MD5(bytes, CC_LONG(bytes.count), &digest)
        return digest
    }

    // MARK: - 设备 UDID 固化

    /// 取一个稳定的 UDID：生成一次后持久化，保证每次启动一致。
    /// NB 不校验 UDID 真伪，但 X-Mme-Device-Id 由它派生，
    /// 所以必须是固定值，否则会触发 Apple 会话 machineID 不匹配。
    public static func stableUDID() -> String {
        let key = "NBAnisetteClient.stableUDID"
        if let saved = UserDefaults.standard.string(forKey: key), !saved.isEmpty {
            return saved
        }
        // 生成 25 位 hex，模仿真实设备 UDID 的形态
        let generated = (0..<25).map { _ in String(format: "%X", Int.random(in: 0...15)) }.joined()
        UserDefaults.standard.set(generated, forKey: key)
        return generated
    }
}

public enum NBAnisetteError: LocalizedError {
    case missingUDID
    case cryptoFailed
    case cryptoStatus(Int)
    case emptyResponse
    case badBase64
    case noPayload
    case incompletePayload
    case noServers
    case serverRejected(code: Int, message: String)

    public var errorDescription: String? {
        switch self {
        case .missingUDID:            return "NB anisette: UDID 未设置"
        case .cryptoFailed:           return "NB anisette: 加解密失败"
        case .cryptoStatus(let s):    return "NB anisette: CCCrypt 状态码 \(s)"
        case .emptyResponse:          return "NB anisette: 服务器返回空"
        case .badBase64:              return "NB anisette: 响应不是合法 base64"
        case .noPayload:              return "NB anisette: 响应缺少 data"
        case .incompletePayload:      return "NB anisette: anisette 字段不完整"
        case .noServers:              return "NB anisette: 配置里没有 loginServers"
        case .serverRejected(let c, let m): return "NB anisette: 服务器拒绝 code=\(c) \(m)"
        }
    }
}

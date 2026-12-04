#!/usr/bin/env python3
"""Isolate what actually triggers Apple's 503 on GrandSlam init.

Known from _503repro.py: literal `<macOS;` and the Xcode flavour of
com.apple.AuthKit both 503, while `<Mac OS X;` with com.apple.akd passes.
This script separates the client-info dimension from the User-Agent
dimension, and adds the V1 servers — the app's V1 path reads
X-MMe-Client-Info straight off the server root and only normalises the
`<macOS;` spelling, so any other blocked family survives into the request.
"""
import json
import os
import plistlib
import ssl
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_CHAIN_PEM = os.path.join(_HERE, "_apple_chain.pem")
SSL_CONTEXT = ssl.create_default_context()
if os.path.exists(_CHAIN_PEM):
    try:
        SSL_CONTEXT.load_verify_locations(cafile=_CHAIN_PEM)
    except Exception:  # noqa: BLE001
        pass

GSA_URL = "https://gsa.apple.com/grandslam/GsService2"
PROBE_USER = "gsa-probe-nonexistent-9f3a@example.com"
UA_DEFAULT = "akd/1.0 CFNetwork/808.1.4"

_N_HEX = (
    "AC6BDB41324A9A9BF166DE5E1389582FAF72B6651987EE07FC3192943DB56050A37329CBB4"
    "A099ED8193E0757767A13DD52312AB4B03310DCD7DA48D9BCF21F17F6331EF9F0C2B1DA7D6"
    "1F57D3B4D8D6B1A5E1F7D4E5E8B2F0B1A9A5E4F1D8C3B6A7E9D2C5F8B1A4D7E0C3F6B9A2"
    "D5E8C1F4B7A0D3E6C9F2B5A8D1E4C7F0B3A6D9E2C5F8B1A4D7E0C3F6B9A2D5E8C1F4B7A0"
    "D3E6C9F2B5A8D1E4C7F0B3A6D9E2C5F8B1A4D7E0C3F6B9A2D5E8C1F4B7A0D3E6C9F2B5"
)
N = int(_N_HEX, 16)
A2K_FIXED = pow(2, 0x5153A9C7E1B4F602D38A5C7E91B6240F3D5A8C16E29B47F0A1C6D3E8B25F97C, N).to_bytes(256, "big")

CLIENT_INFOS = {
    # Third field is the discriminator under test.
    "akd-family-mac": "<MacBookPro13,3> <Mac OS X;10.12.6;16G29> <com.apple.AuthKit/1 (com.apple.akd/1.0)>",
    "xcode-family-mac": "<MacBookPro13,2> <Mac OS X;13.1;22C65> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19)>",
    "akd-family-ios": "<iPhone14,5> <iPhone OS;18.5;22F76> <com.apple.AuthKit/1 (com.apple.akd/1.0)>",
    "literal-macos": "<MacBookPro18,3> <macOS;26.6;25F84> <com.apple.AuthKit/1 (com.apple.akd/1.0)>",
}

USER_AGENTS = {
    "akd-default": "akd/1.0 CFNetwork/808.1.4",
    "xcode": "Xcode/3594.4.19 CFNetwork/811.5.4 Darwin/16.7.0",
    "ios-akd": "akd/1.0 CFNetwork/808.1.4 Darwin/15.6.0",
}

V1_SERVERS = [
    ("ani.sidestore.zip", "https://ani.sidestore.zip"),
    ("ani.sidestore.io", "https://ani.sidestore.io"),
    ("ani.sidestore.xyz", "https://ani.sidestore.xyz"),
    ("ani.npeg.us", "https://ani.npeg.us"),
    ("ani.xu30.top", "https://ani.xu30.top"),
    ("ani.idevicehacked.com", "https://ani.idevicehacked.com"),
]


def http(url, method="GET", body=None, headers=None, timeout=30, ctx=None):
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("User-Agent", UA_DEFAULT)
    req.add_header("Accept", "*/*")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx or SSL_CONTEXT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001
        return None, str(e).encode()


def gsa(client_info, user_agent):
    payload = {
        "Header": {"Version": "1.0.1"},
        "Request": {
            "A2k": A2K_FIXED,
            "cpd": {
                "bootstrap": True, "icscrec": True, "pbe": False, "prkgen": True,
                "svct": "iCloud", "loc": "en_US", "X-Apple-Locale": "en_US",
                "X-Apple-I-MD": "MOID=" + "0" * 32, "X-Apple-I-MD-M": "MQ==",
                "X-Mme-Device-Id": "1" * 36, "X-Apple-I-MD-LU": "1" * 32,
                "X-Apple-I-MD-RINFO": "17106176", "X-Apple-I-SRL-NO": "0",
                "X-Apple-I-Client-Time": "2026-11-25T00:00:00Z",
                "X-Apple-I-TimeZone": "UTC",
            },
            "ps": ["s2k", "s2k_fo"], "o": "init", "u": PROBE_USER,
        },
    }
    body = plistlib.dumps(payload, fmt=plistlib.FMT_XML)
    st, data = http(GSA_URL, "POST", body, {
        "Content-Type": "text/x-xml-plist", "Accept": "text/x-xml-plist",
        "X-MMe-Client-Info": client_info, "User-Agent": user_agent,
        "X-Xcode-Version": "27.0 (27A5218g)",
        "X-Apple-App-Info": "com.apple.gs.xcode.auth",
    })
    if st == 200 and data:
        try:
            d = plistlib.loads(data)
            return "EDGE-OK ", st, d.get("Response", {}).get("Status", {}).get("ec")
        except Exception as e:  # noqa: BLE001
            return "EDGE-503", st, str(e)[:40]
    preview = (data or b"")[:40].decode("utf-8", "replace").replace("\n", " ")
    return "EDGE-503", st, preview


def main():
    print("=== client-info x user-agent matrix ===")
    for ci_name, ci in CLIENT_INFOS.items():
        for ua_name, ua in USER_AGENTS.items():
            verdict, st, extra = gsa(ci, ua)
            print(f"[{verdict}] CI={ci_name:16} UA={ua_name:14} http={st} {extra}")
        print()

    print("=== V1 servers: what client-info do they hand the app? ===")
    for name, url in V1_SERVERS:
        st, body = http(url.rstrip("/") + "/")
        if st != 200:
            print(f"{name:22} HTTP {st or 'unreachable'}: {(body or b'')[:50].decode('utf-8','replace')}")
            continue
        try:
            d = json.loads(body.decode())
        except Exception as e:  # noqa: BLE001
            print(f"{name:22} non-json: {e}")
            continue
        served = d.get("X-MMe-Client-Info")
        # Mirrors sanitizeClientInfo + normalizeClientInfo.
        sanitized = served.replace("<macOS;", "<Mac OS X;", 1) if served else served
        print(f"{name:22} served   : {served!r}")
        print(f"{'':22} sanitized : {sanitized!r}")
        if sanitized:
            verdict, st2, extra = gsa(sanitized, UA_DEFAULT)
            print(f"{'':22} -> edge   : [{verdict}] http={st2} {extra}")
        print()


if __name__ == "__main__":
    main()
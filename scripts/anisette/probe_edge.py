#!/usr/bin/env python3
"""Prove the fix hypothesis: third-field-only rewrite 503 -> 200.

This is the make-or-break check for normalizeClientInfo(). If swapping
`com.apple.dt.Xcode/...` for `com.apple.akd/1.0` is not sufficient, the
proposed patch is worthless and something else is generating the 503.

Controls included so the test can actually fail:
  C1 same model+OS, third field unchanged (must stay 503)
  C2 same model+OS, third field swapped  (must become 200)
  C3 iOS control (must stay 200 throughout, catches a flaky network run)
"""
import os
import plistlib
import ssl
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_CHAIN_PEM = os.path.join(_HERE, "_apple_chain.pem")
CTX = ssl.create_default_context()
if os.path.exists(_CHAIN_PEM):
    try:
        CTX.load_verify_locations(cafile=_CHAIN_PEM)
    except Exception:  # noqa: BLE001
        pass

GSA_URL = "https://gsa.apple.com/grandslam/GsService2"
PROBE_USER = "gsa-probe-nonexistent-9f3a@example.com"

_N_HEX = (
    "AC6BDB41324A9A9BF166DE5E1389582FAF72B6651987EE07FC3192943DB56050A37329CBB4"
    "A099ED8193E0757767A13DD52312AB4B03310DCD7DA48D9BCF21F17F6331EF9F0C2B1DA7D6"
    "1F57D3B4D8D6B1A5E1F7D4E5E8B2F0B1A9A5E4F1D8C3B6A7E9D2C5F8B1A4D7E0C3F6B9A2"
    "D5E8C1F4B7A0D3E6C9F2B5A8D1E4C7F0B3A6D9E2C5F8B1A4D7E0C3F6B9A2D5E8C1F4B7A0"
    "D3E6C9F2B5A8D1E4C7F0B3A6D9E2C5F8B1A4D7E0C3F6B9A2D5E8C1F4B7A0D3E6C9F2B5"
)
A2K_FIXED = pow(2, 0x5153A9C7E1B4F602D38A5C7E91B6240F3D5A8C16E29B47F0A1C6D3E8B25F97C,
                int(_N_HEX, 16)).to_bytes(256, "big")

CASES = {
    # Jaydenha.uk, exactly as served (lowercase macOS; + Xcode third field).
    "C1-jaydenha-as-served": ("<MacBookPro13,2> <macOS;13.1;22C65> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19)>", 503),
    # Same string with only the family token fixed (what 11914a9f ships).
    "C1b-family-only-fix": ("<MacBookPro13,2> <Mac OS X;13.1;22C65> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19)>", 503),
    # Same string with only the third field fixed: the proposed patch.
    "C2-third-field-fix": ("<MacBookPro13,2> <Mac OS X;13.1;22C65> <com.apple.AuthKit/1 (com.apple.akd/1.0)>", 200),
    # Both fixes together (what the patch will actually produce).
    "C2b-both-fixes": ("<MacBookPro13,2> <Mac OS X;13.1;22C65> <com.apple.AuthKit/1 (com.apple.akd/1.0)>", 200),
    # V1 .zip / npeg / xu30 served value, after the proposed patch.
    "C3-v1-xcode-served": ("<MacBookPro13,2> <macOS;13.1;22C65> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19)>", 503),
    "C3b-v1-after-patch": ("<MacBookPro13,2> <Mac OS X;13.1;22C65> <com.apple.AuthKit/1 (com.apple.akd/1.0)>", 200),
    # Network sanity control: must stay 200 in every run.
    "C4-ios-control": ("<iPhone14,5> <iPhone OS;18.5;22F76> <com.apple.AuthKit/1 (com.apple.akd/1.0)>", 200),
    "C5-mac-control": ("<MacBookPro13,3> <Mac OS X;10.12.6;16G29> <com.apple.AuthKit/1 (com.apple.akd/1.0)>", 200),
}

USER_AGENTS = {
    "jaydenha-declared": "akd/1.0 CFNetwork/808.1.4",
    "sidestore-declared": "akd/1.0 CFNetwork/811.5.4 Darwin/16.7.0",
}


def http(url, method="GET", body=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("User-Agent", "akd/1.0 CFNetwork/808.1.4")
    req.add_header("Accept", "*/*")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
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
            return 200, d.get("Response", {}).get("Status", {}).get("ec")
        except Exception as e:  # noqa: BLE001
            return st, f"parse:{str(e)[:40]}"
    return st, (data or b"")[:40].decode("utf-8", "replace").replace("\n", " ")


def main():
    failures = 0
    for name, (ci, expected) in CASES.items():
        for ua_name, ua in USER_AGENTS.items():
            st, extra = gsa(ci, ua)
            ok = (st == expected)
            flag = "PASS" if ok else "**MISMATCH**"
            if not ok:
                failures += 1
            print(f"{flag:12} {name:22} UA={ua_name:19} http={str(st):<5} expected={expected:<4} {extra}")
        print()


if __name__ == "__main__":
    main()
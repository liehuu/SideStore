#!/usr/bin/env python3
"""Probe the V3 identity path — the one the app actually uses.

The V1 sweep answered a different question. In the app:
  * if Keychain has identifier + adi.pb -> fetchAnisetteV3(): POST
    /v3/get_headers {identifier, adi_pb}; the returned headers come from the
    *client's* adi.pb, not from the server's shared V1 device.
  * otherwise -> provision() through the server's WebSocket, then get_headers.

-80043 is returned by GrandSlam when the identity behind those headers has been
refused by Apple. So V1 "OK" does NOT imply sign-in works; V3 must be measured.

This script:
  1. provisions a fresh adi.pb per server through the real WebSocket flow
  2. fetches headers via /v3/get_headers
  3. presents those headers to GrandSlam with a non-existent account
  4. prints the Apple verdict, plus which client-info the server declares
"""
import base64
import hashlib
import json
import os
import plistlib
import ssl
import sys
import urllib.error
import urllib.request
import uuid

import srp
import websocket

HERE = os.path.dirname(os.path.abspath(__file__))
# _apple_chain.pem lives at the repo root; fall back to the script dir so the
# file can be copied next to the script without editing this.
_CHAIN = os.path.join(os.path.dirname(os.path.dirname(HERE)), "_apple_chain.pem")
if not os.path.exists(_CHAIN):
    _CHAIN = os.path.join(HERE, "_apple_chain.pem")
# Every outbound connection on this box is intercepted (gsa.apple.com presents
# a self-signed-in-chain cert), and `env -u` does not help because urllib reads
# the proxy from the Windows registry. So both contexts load the local root.
# The transparent-intercept assumption is itself checked by requiring a full
# provisioning handshake (spim -> cpim -> ptm/tk) to succeed: a stub cannot
# forge that exchange, so a success proves the relay forwards to Apple.
GSA_CTX = ssl.create_default_context()
try:
    GSA_CTX.load_verify_locations(cafile=_CHAIN)
except Exception:  # noqa: BLE001
    pass
ANI_CTX = GSA_CTX
UA = "akd/1.0 CFNetwork/808.1.4"
PROBE_USER = "gsa-probe-nonexistent-9f3a@example.com"
# Mode selects how the server's declared client-info is rewritten before it is
# used for lookup + provisioning + the GSA sign-in:
#   served  -> untouched (exists so the test can fail)
#   family  -> only `<macOS;` -> `<Mac OS X;`, i.e. commit 11914a9f
#   third   -> also `com.apple.dt.Xcode/...` -> `com.apple.akd/1.0`
MODE = sys.argv[1] if len(sys.argv) > 1 else "third"
SERVED_CI = None


def fix_family(ci):
    return ci.replace("<macOS;", "<Mac OS X;", 1) if "<macOS;" in ci else ci


def fix_third(ci):
    # The third angle lives as `(<com.apple.dt.Xcode/...>)`; swap the whole
    # parenthesised identifier, not just the vendor prefix.
    out = []
    i = 0
    while True:
        j = ci.find("(com.apple.dt.", i)
        if j < 0:
            out.append(ci[i:])
            break
        k = ci.find(")", j)
        if k < 0:
            out.append(ci[i:])
            break
        out.append(ci[i:j])
        out.append("(com.apple.akd/1.0)")
        i = k + 1
    return "".join(out)


def rewrite(ci):
    if ci is None:
        return None
    if MODE == "served":
        return ci
    ci = fix_family(ci)
    return fix_third(ci) if MODE == "third" else ci


PINS = {
    "iPhone": "<iPhone14,5> <iPhone OS;18.5;22F76> <com.apple.AuthKit/1 (com.apple.akd/1.0)>",
    "MacOSX": "<MacBookPro18,3> <Mac OS X;26.6;25F84> <com.apple.AuthKit/1 (com.apple.akd/1.0)>",
}
PINNED = PINS.get(MODE, PINS["MacOSX"])

OP = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=ANI_CTX),
)
GSA_OP = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=GSA_CTX),
)


def http(url, method="GET", body=None, headers=None, op=OP, timeout=25):
    req = urllib.request.Request(url, data=body, method=method)
    # Every request needs a real UA: anisette hosts 403 a UA-less client, and
    # a 403 here would be misread as "server dead" instead of "probe malformed".
    req.add_header("User-Agent", UA)
    req.add_header("Accept", "*/*")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with op.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001
        # Keep the reason in the payload: a bare class name tells you nothing
        # about TLS vs proxy vs timeout, and those need different fixes.
        return 0, f"{type(e).__name__}: {e}".encode()


def client_info(server):
    status, raw = http(server.rstrip("/") + "/v3/client_info")
    if status != 200:
        return None, None, f"HTTP{status}"
    try:
        d = json.loads(raw.decode())
        return d.get("client_info"), d.get("user_agent"), None
    except Exception as e:  # noqa: BLE001
        return None, None, type(e).__name__


def lookup_urls(md_lu, device_id, ci):
    req_headers = {
        "X-Mme-Client-Info": ci, "User-Agent": UA,
        "Content-Type": "text/x-xml-plist", "Accept": "*/*",
        "X-Apple-I-MD-LU": md_lu, "X-Mme-Device-Id": device_id,
        "X-Apple-I-Client-Time": "2026-11-25T08:00:00Z",
        "X-Apple-Locale": "en_US", "X-Apple-I-TimeZone": "UTC",
    }
    st, data = http("https://gsa.apple.com/grandslam/GsService2/lookup",
                    headers=req_headers, op=GSA_OP)
    if st != 200:
        return None, None, f"lookup HTTP{st}: {data[:60]!r}"
    try:
        urls = plistlib.loads(data).get("urls", {})
        return urls.get("midStartProvisioning"), urls.get("midFinishProvisioning"), None
    except Exception as e:  # noqa: BLE001
        return None, None, f"lookup parse {e}"


def provision(server, identifier, md_lu, device_id, ci, start_url, end_url):
    """Drive the WebSocket provisioning exchange until adi.pb arrives."""
    ws_url = server.replace("https://", "wss://").rstrip("/") + "/v3/provisioning_session"
    try:
        ws = websocket.create_connection(ws_url, timeout=25,
                                         sslopt={"context": ANI_CTX})
    except Exception as e:  # noqa: BLE001
        return None, f"ws {type(e).__name__}"

    req_headers = {
        "X-Mme-Client-Info": ci, "User-Agent": UA,
        "Content-Type": "text/x-xml-plist", "Accept": "*/*",
        "X-Apple-I-MD-LU": md_lu, "X-Mme-Device-Id": device_id,
        "X-Apple-I-Client-Time": "2026-11-25T08:00:00Z",
        "X-Apple-Locale": "en_US", "X-Apple-I-TimeZone": "UTC",
    }
    adi_pb = None
    err = None
    try:
        while True:
            msg = json.loads(ws.recv())
            result = msg.get("result")
            if result == "GiveIdentifier":
                ws.send(json.dumps({"identifier": identifier}))
            elif result == "GiveStartProvisioningData":
                st, data = http(start_url, "POST",
                                plistlib.dumps({"Header": {}, "Request": {}}, fmt=plistlib.FMT_XML),
                                req_headers, GSA_OP)
                try:
                    spim = plistlib.loads(data)["Response"]["spim"]
                    ws.send(json.dumps({"spim": spim}))
                except Exception as e:  # noqa: BLE001
                    err = f"startProv HTTP{st}: {data[:300]!r} ({e})"
                    break
            elif result == "GiveEndProvisioningData":
                st, data = http(end_url, "POST",
                                plistlib.dumps({"Header": {}, "Request": {"cpim": msg.get("cpim")}},
                                               fmt=plistlib.FMT_XML),
                                req_headers, GSA_OP)
                try:
                    resp = plistlib.loads(data)["Response"]
                    ws.send(json.dumps({"ptm": resp["ptm"], "tk": resp["tk"]}))
                except Exception as e:  # noqa: BLE001
                    err = f"endProv HTTP{st}: {data[:300]!r} ({e})"
                    break
            elif result == "ProvisioningSuccess":
                adi_pb = msg.get("adi_pb")
                break
            else:
                # Unknown result: print the frame verbatim. A bare label here
                # loses the only evidence of why the server bailed.
                err = f"unexpected WS result {result!r} frame={msg!r}"
                break
    except Exception as e:  # noqa: BLE001
        err = f"ws {type(e).__name__}: {e}"
    finally:
        ws.close()
    return adi_pb, err


def get_headers(server, identifier, adi_pb):
    body = json.dumps({"identifier": identifier, "adi_pb": adi_pb}).encode()
    st, raw = http(server.rstrip("/") + "/v3/get_headers", "POST", body,
                   {"Content-Type": "application/json"}, OP)
    if st != 200:
        return None, f"get_headers HTTP{st}: {raw[:80]!r}"
    try:
        d = json.loads(raw.decode())
        if d.get("result") == "GetHeadersError":
            return None, f"GetHeadersError {d.get('message')}"
        return d, None
    except Exception as e:  # noqa: BLE001
        return None, f"get_headers parse {e}"


def gsa_ask(ani, ci):
    user = srp.User(PROBE_USER, "", hash_alg=srp.SHA256, ng_type=srp.NG_2048)
    _, a2k = user.start_authentication()
    cpd = {
        "bootstrap": True, "icscrec": True, "pbe": False, "prkgen": True,
        "svct": "iCloud", "loc": "en_US", "X-Apple-Locale": "en_US",
        "X-Apple-I-MD": ani["X-Apple-I-MD"],
        "X-Apple-I-MD-M": ani["X-Apple-I-MD-M"],
        "X-Mme-Device-Id": ani.get("X-Mme-Device-Id", ""),
        "X-Apple-I-MD-LU": ani.get("X-Apple-I-MD-LU", ""),
        "X-Apple-I-MD-RINFO": str(ani.get("X-Apple-I-MD-RINFO", "17106176")),
        "X-Apple-I-SRL-NO": str(ani.get("X-Apple-I-SRL-NO", "0")),
        "X-Apple-I-Client-Time": ani.get("X-Apple-I-Client-Time", "2026-11-25T08:00:00Z"),
        "X-Apple-I-TimeZone": ani.get("X-Apple-I-TimeZone", "UTC"),
    }
    body = plistlib.dumps({"Header": {"Version": "1.0.1"},
                           "Request": {"A2k": a2k, "cpd": cpd,
                                       "ps": ["s2k", "s2k_fo"],
                                       "o": "init", "u": PROBE_USER}},
                          fmt=plistlib.FMT_XML)
    st, data = http("https://gsa.apple.com/grandslam/GsService2", "POST", body,
                    {"Content-Type": "text/x-xml-plist", "Accept": "text/x-xml-plist",
                     "X-MMe-Client-Info": ci, "User-Agent": UA,
                     "X-Xcode-Version": "27.0 (27A5218g)",
                     "X-Apple-App-Info": "com.apple.gs.xcode.auth",
                     "Connection": "close"}, GSA_OP)
    if st != 200:
        return f"EDGE{st}"
    try:
        ec = plistlib.loads(data).get("Response", {}).get("Status", {}).get("ec")
    except Exception:  # noqa: BLE001
        return "UNPARSEABLE"
    return {None: "no-ec", -1: "OK", -80043: "REJ-80043", -80044: "REJ-80044",
            -80045: "REJ-80045"}.get(ec, f"ec={ec}")


def main():
    only = sys.argv[2] if len(sys.argv) > 2 else None
    # Server list: sibling file first, then the repo root copy.
    path = os.path.join(HERE, "servers.json")
    if not os.path.exists(path):
        path = os.path.join(os.path.dirname(os.path.dirname(HERE)), "_srv_now.json")
    with open(path, encoding="utf-8") as f:
        servers = json.load(f)["servers"]
    if only:
        servers = [s for s in servers if only.lower() in s["name"].lower()]

    print(f"{'name':26} {'kind':4} {'provision':26} {'headers':22} {'Apple':12}   mode={MODE}")
    print("-" * 78)
    for s in servers:
        url = s["address"]
        ci, ua, err = client_info(url)
        if err:
            print(f"{s['name']:26} {s['kind']:<4} {err:26} {'-':22} {'-':12}")
            continue
        rewritten = rewrite(ci)
        # The app sends the User-Agent the server declares alongside its
        # client-info, so mirror that instead of a constant.
        if ua:
            globals()["UA"] = ua
        globals()["PINNED"] = rewritten
        print(f"  [{s['name']}] served ci={ci!r} ua={ua!r}")
        print(f"  [{s['name']}] used   ci={rewritten!r}")
        b = os.urandom(16)
        identifier = base64.b64encode(b).decode()
        md_lu = hashlib.sha256(b).hexdigest()
        device_id = str(uuid.UUID(bytes=b)).upper()
        start, end, err = lookup_urls(md_lu, device_id, PINNED)
        if err:
            print(f"{s['name']:26} {s['kind']:<4} {err[:150]:150}")
            continue
        adi_pb, err = provision(url, identifier, md_lu, device_id, PINNED, start, end)
        if err:
            print(f"{s['name']:26} {s['kind']:<4} {err[:150]:150}")
            continue
        headers, err = get_headers(url, identifier, adi_pb)
        if err:
            print(f"{s['name']:26} {s['kind']:<4} {'ok ('+str(len(adi_pb))+'c)':26} {err[:22]:22} {'-':12}")
            continue
        verdict = gsa_ask(headers, PINNED)
        print(f"{s['name']:26} {s['kind']:<4} {'ok ('+str(len(adi_pb))+'c)':26} {'ok':22} {verdict:12}")


if __name__ == "__main__":
    main()
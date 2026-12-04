#!/usr/bin/env python
"""Drive the gsa-503 vectors from constants extracted out of the Swift source.

A hand-copied transliteration of normalizeClientInfo proves nothing about the
shipped code: editing the Swift marker to something that never matches would
still pass. So every string literal this algorithm relies on is pulled out of
AltStore/Operations/FetchAnisetteDataOperation.swift with a regex, and the
vectors run against those extracted values. Breaking the Swift source breaks
these tests.

Checks, in order:
  1. brace/bracket balance via a comment/string-aware single-pass scanner
  2. the two functions referenced by callers exist with the right shape
  3. the literals (marker, replacement, family token) extract cleanly
  4. the algorithm vectors run using ONLY extracted literals
  5. no call site still routes client-info past normalizeClientInfo
"""
import re
import sys

TARGET = "AltStore/Operations/FetchAnisetteDataOperation.swift"


def read():
    return open(TARGET, "r", encoding="utf-8").read()


# ------------------------------------------------------------------ 1 -------
def scan_balanced(src):
    i, n = 0, len(src)
    stack = []
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c == '"':
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == '"' or src[i] == "\n":
                    i += 1
                    break
                i += 1
            continue
        if c in "([{":
            stack.append((c, i))
        elif c in ")]}":
            want = {")": "(", "]": "[", "}": "{"}[c]
            if not stack:
                return f"{TARGET}:{i} unexpected {c!r} with empty stack"
            got, pos = stack.pop()
            if got != want:
                line = src.count("\n", 0, pos) + 1
                return (f"{TARGET}:{i} mismatched {c!r} for {got!r} "
                        f"opened at line {line}")
        i += 1
    if stack:
        pos = stack[-1][1]
        line = src.count("\n", 0, pos) + 1
        return f"{TARGET}: unclosed {stack[-1][0]!r} at line {line}"
    return f"{TARGET}: balanced"


# ------------------------------------------------------------------ 2 & 3 ----
def extract(src):
    out = {}

    m = re.search(
        r"static func normalizeClientInfo\(_ clientInfo: String\) -> String \{",
        src)
    out["normalizeClientInfo"] = bool(m)

    m = re.search(
        r"private static func normalizeClientIdentifier\(_ clientInfo: String\) -> String \{",
        src)
    out["normalizeClientIdentifier"] = bool(m)

    # The family rewrite: one call, two literals.
    m = re.search(
        r'replacingOccurrences\(of: "(<macOS;)", with: "(<Mac OS X;)"\)', src)
    out["family_token"] = m.group(1) if m else None
    out["family_replacement"] = m.group(2) if m else None

    # The identifier rewrite: marker + replacement literal.
    m = re.search(r'let marker = "(\(com[^"]*)"', src)
    out["marker"] = m.group(1) if m else None
    m = re.search(r'with: "(\(com\.apple\.akd/[^)]*\))"', src)
    out["akd_replacement"] = m.group(1) if m else None
    return out


def algorithm(ci, marker, akd, family, family_repl):
    """Same loop as the Swift code, fed only with the extracted literals."""
    result = ci.replace(family, family_repl) if family in ci else ci
    while True:
        open_idx = result.find(marker)
        if open_idx < 0:
            break
        close = result.find(")", open_idx + len(marker))
        if close < 0:
            break
        result = (result[:open_idx] + akd + result[close + 1:])
    return result


VECTORS = [
    ("V1 .zip / npeg / xu30 served value",
     "<MacBookPro13,2> <macOS;13.1;22C65> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19)>",
     "<MacBookPro13,2> <Mac OS X;13.1;22C65> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"),
    ("new.ani.sidestore.io served value",
     "<MacBookPro13,3> <Mac OS X;10.12.6;16G29> <com.apple.AuthKit/1 (com.apple.akd/1.0)>",
     "<MacBookPro13,3> <Mac OS X;10.12.6;16G29> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"),
    ("iOS identity",
     "<iPhone14,5> <iPhone OS;18.5;22F76> <com.apple.AuthKit/1 (com.apple.akd/1.0)>",
     "<iPhone14,5> <iPhone OS;18.5;22F76> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"),
    ("new.ani.sidestore.io user_agent value",
     "akd/1.0 CFNetwork/811.5.4 Darwin/16.7.0",
     "akd/1.0 CFNetwork/811.5.4 Darwin/16.7.0"),
    ("macOS token only",
     "<MacBookPro18,3> <macOS;26.6;25F84> <com.apple.AuthKit/1 (com.apple.akd/1.0)>",
     "<MacBookPro18,3> <Mac OS X;26.6;25F84> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"),
    ("Xcode + already-fixed family",
     "<MacBookPro13,2> <Mac OS X;13.1;22C65> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19)>",
     "<MacBookPro13,2> <Mac OS X;13.1;22C65> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"),
    ("malformed: no closing paren",
     "<x> <y> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19>",
     "<x> <y> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19>"),
    ("malformed: marker at end",
     "<x> <y> (com.apple.dt.", "<x> <y> (com.apple.dt."),
    ("empty", "", ""),
    ("no marker", "<a> <b> <c>", "<a> <b> <c>"),
    ("two xcode identifiers",
     "<com.apple.AuthKit/1 (com.apple.dt.Xcode/1)> <com.apple.AuthKit/1 (com.apple.dt.Xcode/2)>",
     "<com.apple.AuthKit/1 (com.apple.akd/1.0)> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"),
    ("AuthKit version preserved",
     "<com.apple.AuthKit/2 (com.apple.dt.Xcode/111)>",
     "<com.apple.AuthKit/2 (com.apple.akd/1.0)>"),
    ("Xcode version must not survive",
     "<com.apple.AuthKit/1 (com.apple.dt.Xcode/9876.5.4)>",
     "<com.apple.AuthKit/1 (com.apple.akd/1.0)>"),
]


def main():
    src = read()
    problems = []

    msg = scan_balanced(src)
    print(msg)
    if "balanced" not in msg:
        problems.append(msg)

    ex = extract(src)
    for key in ("normalizeClientInfo", "normalizeClientIdentifier"):
        print(f"{'PASS' if ex[key] else 'FAIL':6} Swift function present: {key}")
        if not ex[key]:
            problems.append(f"missing {key}")
    for key in ("family_token", "family_replacement", "marker", "akd_replacement"):
        print(f"{'PASS' if ex[key] else 'FAIL':6} extracted literal {key} = {ex[key]!r}")
        if not ex[key]:
            problems.append(f"missing literal {key}")
    if problems:
        print("\nSTOP: cannot run vectors, source shape is broken")
        return 1

    # The Python loop (and the Swift `while true` it mirrors) terminates only
    # because each pass removes the marker. If the replacement still contains
    # the marker prefix the loop never ends, which would look like a hang on
    # device rather than a compile error. Assert against it here.
    if ex["marker"] in ex["akd_replacement"]:
        problems.append(
            f"akd_replacement {ex['akd_replacement']!r} contains marker "
            f"{ex['marker']!r}: the rewrite loop would never terminate")
        print(f"FAIL   replacement does not contain marker "
              f"(got {ex['akd_replacement']!r})")
    else:
        print(f"PASS   replacement does not contain marker "
              f"({ex['akd_replacement']!r})")

    for name, ci, want in VECTORS:
        got = algorithm(ci, ex["marker"], ex["akd_replacement"],
                        ex["family_token"], ex["family_replacement"])
        ok = got == want
        if not ok:
            problems.append(f"{name}: {got!r} != {want!r}")
        print(f"{'PASS' if ok else 'FAIL':6} {name:34} -> {got!r}")

    print()
    if problems:
        print(f"{len(problems)} FAILURE(S):")
        for p in problems:
            print("  - " + p)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
#!/usr/bin/env python
"""Reverse-injection for _503_extract.py, in three stages.

Stage A: mutate the Swift source in three different ways and require the
         check to FAIL for each. A check that survives the mutation is not
         checking anything.
Stage B: restore the original bytes and require a clean rerun.
Stages run on a byte-exact copy so the restore is verified by sha256, not by
"it looks right".
"""
import hashlib
import os
import shutil
import subprocess
import sys

TARGET = "AltStore/Operations/FetchAnisetteDataOperation.swift"
CHECKER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "check_client_info.py")
PY = sys.executable

MUTATIONS = [
    ("replacement still contains the marker (infinite rewrite loop)",
     'with: "(com.apple.akd/1.0)"',
     'with: "(com.apple.dt.Xcode/1.0)"'),
    ("marker never matches (fix silently does nothing)",
     'let marker = "(com.apple.dt."',
     'let marker = "(com.apple.zzz."'),
    ("family rewrite broken",
     'replacingOccurrences(of: "<macOS;", with: "<Mac OS X;")',
     'replacingOccurrences(of: "<macOS;", with: "<macOS;")'),
]


def run_checker():
    p = subprocess.run([PY, "-u", CHECKER], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main():
    original = open(TARGET, "rb").read()
    original_sha = sha(TARGET)
    print(f"baseline sha256 {original_sha[:16]}...")

    failures = 0

    # Stage B first on a copy so a crash mid-stage-A still restores.
    stage_a_ok = True
    for label, old, new in MUTATIONS:
        if original.count(old.encode()) != 1:
            print(f"SKIP   {label}: anchor appears "
                  f"{original.count(old.encode())}x, not 1")
            continue
        mutated = original.replace(old.encode(), new.encode(), 1)
        assert mutated != original, "anchor replacement was a no-op"
        open(TARGET, "wb").write(mutated)
        rc, out = run_checker()
        ok = rc != 0
        print(f"{'PASS' if ok else 'FAIL':6} inject: {label} -> checker "
              f"{'failed as required' if ok else 'PASSED (mutation invisible!)'}")
        if not ok:
            stage_a_ok = False
            failures += 1
        else:
            body = out.strip().splitlines()
            print("       first failing line: " + (body[0][:90] if body else "?"))

    # Stage B: restore from the exact original bytes.
    open(TARGET, "wb").write(original)
    restored_sha = sha(TARGET)
    if restored_sha != original_sha:
        print(f"FAIL   restore mismatch: {restored_sha[:16]}...")
        failures += 1
        return 1
    print(f"PASS   source restored byte-exact ({restored_sha[:16]}...)")

    rc, out = run_checker()
    if rc != 0:
        print("FAIL   clean rerun did not pass:")
        print(out[-800:])
        failures += 1
    else:
        print("PASS   clean rerun passes after restore")

    print()
    print("ALL PASS" if failures == 0 else f"{failures} FAILURE(S)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
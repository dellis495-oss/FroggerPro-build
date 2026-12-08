#!/usr/bin/env python3
# Ryū KaeruOS: after an `m update-api` API-lint failure, append ONLY the new
# UnflaggedApi entries (GrapheneOS system/module-lib APIs predate @FlaggedApi)
# from Soong's regenerated lint baselines into frameworks/base/core/api/*-lint-baseline.txt.
# Other regenerated noise (UnresolvedLink, RequiresPermission, ...) is left out.
# Run from the tree root:  python3 -I frogger-build/patches-gmscompat/baseline-unflagged-api.py
import os, re, sys

SURFACES = {
    "api-stubs-docs-non-updatable": "lint-baseline.txt",
    "system-api-stubs-docs-non-updatable": "system-lint-baseline.txt",
    "module-lib-api-stubs-docs-non-updatable": "module-lib-lint-baseline.txt",
    "test-api-stubs-docs-non-updatable": "test-lint-baseline.txt",
}
GEN = "out/soong/.intermediates/frameworks/base/api/{}/android_common/everything/api_lint_baseline.txt"
DST = "frameworks/base/core/api/{}"
# Reports older than the port's own sources are stale (from a pre-port build).
PORT_REF = "frameworks/base/core/java/android/app/compat/gms/GmsCompat.java"


def blocks(path):
    out, cur = [], None
    with open(path) as f:
        for line in f.read().splitlines():
            if re.match(r"^[A-Za-z]+: ", line):
                cur = [line]
                out.append(cur)
            elif cur is not None and line.startswith("    "):
                cur.append(line)
    return ["\n".join(b) for b in out]


total = 0
for mod, base in SURFACES.items():
    gen, dst = GEN.format(mod), DST.format(base)
    if not os.path.exists(gen):
        continue
    if os.path.getmtime(gen) < max(os.path.getmtime(dst), os.path.getmtime(PORT_REF)):
        print(f"{base}: lint report is stale, skipped")
        continue
    old = set(blocks(dst)) if os.path.exists(dst) else set()
    add = [b for b in blocks(gen) if b.startswith("UnflaggedApi: ") and b not in old and "/sbox/" not in b]
    if add:
        text = open(dst).read().rstrip("\n") if os.path.exists(dst) else "// Baseline format: 1.0"
        with open(dst, "w") as f:
            f.write(text + "\n\n\n" + "\n\n\n".join(add) + "\n")
    print(f"{base}: +{len(add)} UnflaggedApi")
    total += len(add)
sys.exit(0 if total else 1)

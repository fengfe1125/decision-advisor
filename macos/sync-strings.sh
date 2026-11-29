#!/usr/bin/env zsh
# 用编译器从 Swift 源码提取界面文案，同步进 Resources/Localizable.xcstrings。
# 新键会以“未翻译”状态加入（英文界面暂时显示中文原文），已删除的键标记为 stale。
# 同步后在 Xcode 中打开 Localizable.xcstrings 补英文，或直接编辑 JSON。
set -euo pipefail

MACOS_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$MACOS_DIR"

# 独立的 scratch 目录 + 每次清空：增量编译只会为改动过的文件生成 .stringsdata，
# 不完整的输入会让 sync 把其余键误标为 stale。
SCRATCH="$MACOS_DIR/.build/l10n"
OUT_DIR="$SCRATCH/stringsdata"
rm -rf "$SCRATCH"
mkdir -p "$OUT_DIR"

swift build -c debug --scratch-path "$SCRATCH" \
  -Xswiftc -emit-localized-strings \
  -Xswiftc -emit-localized-strings-path -Xswiftc "$OUT_DIR"

typeset -a args
for f in "$OUT_DIR"/*.stringsdata; do
  args+=(--stringsdata "$f")
done
xcrun xcstringstool sync Resources/Localizable.xcstrings "${args[@]}"

python3 - <<'PY'
import json, re
d = json.load(open("Resources/Localizable.xcstrings"))
missing = [k for k, v in d["strings"].items()
           if v.get("shouldTranslate", True) and "en" not in v.get("localizations", {})
           and re.search("[\u4e00-\u9fff]", k)]
stale = [k for k, v in d["strings"].items() if v.get("extractionState") == "stale"]
print(f"{len(d['strings'])} keys · {len(missing)} missing English · {len(stale)} stale")
for k in missing[:30]:
    print("  missing:", k)
PY

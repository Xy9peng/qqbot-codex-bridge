#!/bin/bash
# 2026/12/23 17:11:00  Maintainers  运行语法及内存权限测试，不调用真实 QQ。
set -euo pipefail
cd "$(dirname "$0")"
for f in install.sh gmail.sh qq-install.sh; do bash -n "$f"; done
for f in qq*.mjs; do node --check "$f"; done
python3 -B -c 'import ast, pathlib; [ast.parse(f.read_text(encoding="utf-8")) for f in pathlib.Path(".").glob("*.py")]'
node qq-access.test.mjs

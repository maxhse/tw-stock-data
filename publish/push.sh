#!/usr/bin/env bash
# 把整理好的檔提交到 site 分支：push.sh <site 分支的資料夾> <名稱> <路徑…>。沒變就不提交；別的流程剛推過就重新接上再推
set -euo pipefail
cd "$1"; name=$2; shift 2
git config user.name "github-actions"
git config user.email "github-actions@users.noreply.github.com"
git add --sparse -A -- "$@"
if git diff --cached --quiet; then echo "沒有變"; exit 0; fi
git commit -q -m "$name $(TZ=Asia/Taipei date '+%Y-%m-%d %H:%M')"
for t in 1 2 3 4 5; do git pull -q --rebase origin site && git push -q origin HEAD:site && exit 0; sleep $((t * 5)); done
echo "推送失敗"; exit 1

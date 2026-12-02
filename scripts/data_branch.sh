#!/usr/bin/env bash
# data 分支(公開網頁 + 預報 JSON + 歷史/真值/模型)的掛載與發布。
#   mount    把 data 分支掛成 ./data(不存在就建孤兒分支)
#   publish  把 ./data 整個做成「單一 orphan commit」強制推上 data 分支 → 每小時一次也不會讓 repo 無限膨脹(舊 commit 無人引用,GitHub 會回收)
#            沒有變動就不推(輸出 published=false),有推才輸出 published=true 供後續步驟判斷
set -euo pipefail
REPO="${GITHUB_REPOSITORY:?GITHUB_REPOSITORY 未設定}"
case "${1:-}" in
  mount)
    git config --global --add safe.directory "$PWD"
    rm -rf data
    git worktree prune
    if git ls-remote --exit-code --heads origin data >/dev/null 2>&1; then
      git fetch --no-tags --depth=1 origin data
      git worktree add -B data data origin/data
    else
      git worktree add --detach data
      git -C data checkout --orphan data
      git -C data rm -rf . >/dev/null 2>&1 || true
    fi ;;
  publish)
    cd data
    if [ -z "$(git status --porcelain)" ]; then
      echo "沒有變動,不發布"; echo "published=false" >> "${GITHUB_OUTPUT:-/dev/null}"; exit 0
    fi
    git config user.name "github-actions[bot]"
    git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
    git checkout -q --orphan snapshot
    git add -A
    git commit -q -m "forecast $(date -u +%FT%TZ)"
    git push --force "https://x-access-token:${GITHUB_TOKEN:?GITHUB_TOKEN 未設定}@github.com/${REPO}.git" snapshot:data
    echo "published=true" >> "${GITHUB_OUTPUT:-/dev/null}" ;;
  *) echo "用法: data_branch.sh mount|publish" >&2; exit 2 ;;
esac

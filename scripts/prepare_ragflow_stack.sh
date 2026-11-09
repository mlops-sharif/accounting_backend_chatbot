#!/usr/bin/env bash
# Sparse-checkout RAGFlow v1.0.0 docker/ and merge .env.ragflow.example over it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$ROOT/docker/ragflow/upstream"
EXAMPLE="$ROOT/docker/ragflow/.env.ragflow.example"
MERGED="$ROOT/docker/ragflow/.env"
TAG="${RAGFLOW_GIT_TAG:-v1.0.0}"
REPO="${RAGFLOW_GIT_REPO:-https://github.com/infiniflow/ragflow.git}"

if [[ ! -f "$DEST/docker/docker-compose.yml" ]]; then
  rm -rf "$DEST"
  mkdir -p "$DEST"
  git clone --depth 1 --branch "$TAG" --filter=blob:none --sparse "$REPO" "$DEST"
  git -C "$DEST" sparse-checkout set docker
fi

pinned="$(git -C "$DEST" describe --tags --exact-match 2>/dev/null || git -C "$DEST" rev-parse --short HEAD)"
echo "RAGFlow stack at $DEST ($pinned)"

python3 - "$DEST/docker/.env" "$EXAMPLE" "$MERGED" <<'PY'
import sys
from pathlib import Path

upstream_path, example_path, merged_path = map(Path, sys.argv[1:])
base = upstream_path.read_text(encoding="utf-8").splitlines()
overrides: dict[str, str] = {}
for line in example_path.read_text(encoding="utf-8").splitlines():
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        continue
    key, value = stripped.split("=", 1)
    overrides[key.strip()] = value

seen: set[str] = set()
out: list[str] = []
for line in base:
    if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
        out.append(line)
        continue
    key = line.split("=", 1)[0].strip()
    if key in overrides:
        out.append(f"{key}={overrides[key]}")
        seen.add(key)
    else:
        out.append(line)

missing = [f"{key}={value}" for key, value in overrides.items() if key not in seen]
if missing:
    out.append("")
    out.append("# Added from .env.ragflow.example")
    out.extend(missing)

text = "\n".join(out) + "\n"
merged_path.write_text(text, encoding="utf-8")
upstream_path.write_text(text, encoding="utf-8")
print(f"Wrote {merged_path}")
print(f"Wrote {upstream_path}")
PY

echo "Next: ./scripts/up_ragflow.sh"

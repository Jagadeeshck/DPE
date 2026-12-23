#!/usr/bin/env bash
# Build the four DPE images and tag each with <VERSION> and <VERSION>-<short git sha>. `latest` is never used.
#
#   scripts/build_images.sh                 build all four images
#   scripts/build_images.sh dpe-api         build selected images
#   REGISTRY=registry.example.com/dpe scripts/build_images.sh
#   PUSH=true scripts/build_images.sh       push after building (the caller's credentials are used)
#   PRINT_TAGS=true scripts/build_images.sh print the tags and exit without building
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

VERSION="$(tr -d '[:space:]' < VERSION)"
SHA="$(git rev-parse --short=12 HEAD)"
REGISTRY="${REGISTRY:-}"
PREFIX="${REGISTRY:+${REGISTRY%/}/}"
# Docker tags allow [A-Za-z0-9_.-], so the version and the sha are joined with a dash.
TAG_VERSION="$VERSION"
TAG_SHA="${VERSION}-${SHA}"

spec_for() {
  case "$1" in
    dpe-api) echo "Dockerfile:api" ;;
    dpe-worker) echo "Dockerfile:worker" ;;
    dpe-scheduled-worker) echo "Dockerfile:scheduled-worker" ;;
    dpe-frontend) echo "Dockerfile.frontend:" ;;
    *) echo "" ;;
  esac
}
ALL=(dpe-api dpe-frontend dpe-worker dpe-scheduled-worker)
IMAGES=("${ALL[@]}")
[ $# -eq 0 ] || IMAGES=("$@")

if [ "${PRINT_TAGS:-false}" = "true" ]; then
  for name in "${IMAGES[@]}"; do
    echo "${PREFIX}${name}:${TAG_VERSION}"
    echo "${PREFIX}${name}:${TAG_SHA}"
  done
  exit 0
fi

for name in "${IMAGES[@]}"; do
  spec="$(spec_for "$name")"
  [ -n "$spec" ] || { echo "unknown image: $name" >&2; exit 2; }
  file="${spec%%:*}"
  target="${spec#*:}"
  args=(build -f "$file" --build-arg "VERSION=${VERSION}" --build-arg "VCS_REF=${SHA}"
        -t "${PREFIX}${name}:${TAG_VERSION}" -t "${PREFIX}${name}:${TAG_SHA}")
  [ -z "$target" ] || args+=(--target "$target")
  echo "==> ${name} (${TAG_VERSION}, ${TAG_SHA})"
  docker "${args[@]}" .
  if [ "${PUSH:-false}" = "true" ]; then
    docker push "${PREFIX}${name}:${TAG_VERSION}"
    docker push "${PREFIX}${name}:${TAG_SHA}"
  fi
done

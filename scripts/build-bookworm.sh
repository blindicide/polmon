#!/usr/bin/env bash
# Freeze against Debian 12's glibc even when the development host is newer.
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:?pass an empty output directory}
mkdir -p "$out"
out=$(realpath "$out")
if [[ -n $(ls -A "$out") ]]; then
    echo "Expected an empty output directory" >&2
    exit 2
fi
version=$(.venv/bin/python -c 'from polmon.version import __version__; print(__version__)')
epoch=$(git log -1 --format=%ct)
name="polmon-$version-linux-x64"
docker run --rm -v "$PWD:/repo:ro" -v "$out:/out" -w /repo \
  -v "$(command -v uv):/usr/bin/uv:ro" -e "OWNER=$(id -u):$(id -g)" -e "NAME=$name" \
  python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 \
  bash -euc '
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends binutils libglib2.0-0 libxcb-cursor0 \
      libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 \
      libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libxcb-xfixes0 libegl1 libgl1 \
      libfontconfig1 libdbus-1-3
    export UV_PROJECT_ENVIRONMENT=/tmp/venv QT_QPA_PLATFORM=offscreen
    uv sync --frozen --extra gui --extra build --python /usr/local/bin/python
    /tmp/venv/bin/python -m polmon.client.icon /out/polmon.png
    /tmp/venv/bin/pyinstaller --distpath /out --workpath /tmp/work packaging/linux/polmon-client.spec
    install -m 0755 packaging/linux/polmon-backend "/out/$NAME/polmon-backend"
    "/out/$NAME/polmon-client" --local-backend-self-test
    "/out/$NAME/polmon-client" --self-test
    chown -R "$OWNER" /out
  '
.venv/bin/python scripts/build-linux-packages.py --bundle "$out/$name" --icon "$out/polmon.png" \
  --backend-launcher packaging/linux/polmon-backend --output "$out" \
  --version "$version" --epoch "$epoch"
(
  cd "$out"
  sha256sum --check --strict SHA256SUMS-packages.txt
  tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$epoch" -cf - "$name" |
    gzip -n -9 > "$name.tar.gz"
  sha256sum "$name.tar.gz" > "$name.tar.gz.sha256"
)

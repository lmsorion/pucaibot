#!/bin/bash
# author:AI_orion 安装 buildkit v0.11.6，不改 containerd 与 kubelet
set -euo pipefail
VER=v0.11.6
if [[ -x /usr/local/bin/buildkitd && -x /usr/local/bin/buildctl ]]; then
  echo "buildkit already installed: $(/usr/local/bin/buildctl --version | head -1)"
else
  tmp=$(mktemp -d)
  url="https://github.com/moby/buildkit/releases/download/${VER}/buildkit-${VER}.linux-amd64.tar.gz"
  curl -fsSL "$url" -o "$tmp/buildkit.tgz"
  tar -C "$tmp" -xzf "$tmp/buildkit.tgz"
  install -m 0755 "$tmp/bin/buildkitd" /usr/local/bin/buildkitd
  install -m 0755 "$tmp/bin/buildctl" /usr/local/bin/buildctl
fi
install -d /etc/buildkit
script_dir=$(cd "$(dirname "$0")" && pwd)
install -m 0644 "$script_dir/buildkit/buildkitd.toml" /etc/buildkit/buildkitd.toml
install -m 0644 "$script_dir/buildkit/buildkit.service" /etc/systemd/system/buildkit.service
systemctl daemon-reload
systemctl enable --now buildkit
for _ in 1 2 3 4 5 6 7 8 9 10; do
  if buildctl --addr unix:///run/buildkit-k8s.io/buildkitd.sock debug workers; then
    exit 0
  fi
  sleep 1
done
exit 1

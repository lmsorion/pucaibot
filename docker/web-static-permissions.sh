#!/bin/sh
# author:AI_orion 启动前补齐前端增量镜像中静态目录的遍历权限和文件的读取权限。
set -eu

static_root=/usr/share/nginx/html
find "$static_root" -type d ! -perm -555 -exec chmod a+rx {} +
find "$static_root" -type f ! -perm -444 -exec chmod a+r {} +

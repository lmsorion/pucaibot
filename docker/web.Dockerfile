FROM docker.1ms.run/library/nginx:1.27-alpine
COPY web/nginx.conf /etc/nginx/conf.d/default.conf
COPY web/static /usr/share/nginx/html
COPY --chmod=0755 docker/web-static-permissions.sh /docker-entrypoint.d/40-web-static-permissions.sh
# author:AI_orion 静态文件要对 nginx 用户可读，避免新建脚本变成 403
RUN chmod -R a+rX /usr/share/nginx/html /etc/nginx/conf.d/default.conf

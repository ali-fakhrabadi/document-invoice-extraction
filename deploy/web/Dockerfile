# syntax=docker/dockerfile:1
# Phase 1 entry point: an unprivileged nginx that proxies /api/ and serves a placeholder page.
# The review UI (frontend/) replaces the placeholder in a later phase.
FROM nginxinc/nginx-unprivileged:1.30.6-alpine3.24@sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03
# Security fixes released after the base image was built: Alpine packages, and nginx itself
# from nginx.org's signed repository (1.30.7 fixes two CVEs Trivy reports in 1.30.6). The
# unused dynamic modules are removed rather than kept at the old version.
ARG NGINX_FIXED=1.30.7-r1
USER root
RUN apk upgrade --no-cache \
 && apk del --no-cache nginx-module-geoip nginx-module-image-filter nginx-module-njs nginx-module-xslt \
 && apk add --no-cache -X https://nginx.org/packages/alpine/v3.24/main "nginx=${NGINX_FIXED}" \
 && rm -f /etc/nginx/*.apk-new \
 && nginx -t
USER 101
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html /usr/share/nginx/html/index.html
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1

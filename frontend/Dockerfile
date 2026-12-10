FROM node:24-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4 AS builder
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:alpine@sha256:15306c4d74667b1bc983f3683fd35331b2eceb1325c860df6905b568b3a0ebbb
# `apk upgrade` picks up Alpine package-index security patches (e.g.
# libuuid) that land between base-image rebuilds.
# CI passes the current week, so a cached layer is never more than a week old.
# Without it the build cache keeps serving the packages of an earlier build.
ARG OS_PATCH_WEEK=""
RUN echo "OS patches: ${OS_PATCH_WEEK:-local build}" \
    && apk update && apk upgrade --no-cache
COPY --from=builder /app/dist /usr/share/nginx/html
# The default config lives in the image, so it always matches the snippet
# below (#131). At start-up 90-irdoc-select-conf.sh installs the install's own
# docker/nginx/local/nginx.conf instead when there is one (#114).
COPY nginx/default.conf /etc/nginx/irdoc/default.conf
COPY nginx/default.conf /etc/nginx/conf.d/default.conf
COPY --chmod=755 nginx/90-irdoc-select-conf.sh /docker-entrypoint.d/90-irdoc-select-conf.sh
# Security headers live in the image so upgrades update them; the upgrade
# paths run irdoc-nginx-migrate to switch an old local nginx.conf over (#57).
COPY nginx/irdoc-security-headers.conf /etc/nginx/snippets/irdoc-security-headers.conf
COPY --chmod=755 nginx/irdoc-nginx-migrate.sh /usr/local/bin/irdoc-nginx-migrate
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]

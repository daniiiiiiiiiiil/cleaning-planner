FROM oven/bun:1 AS build

WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile
COPY . .
RUN bun run build

FROM nginx:1.27-alpine

RUN apk add --no-cache openssl

# В стоковом образе nginx уже есть общий access_log с форматом main (сырой $request).
# Отключаем его, чтобы токены не попадали в лог вторым, немаскированным форматом:
# в conf.d/default.conf подключается access_log security с map $request_uri.
RUN sed -i 's|^[[:space:]]*access_log[[:space:]].*;$|# disabled: Office-bot пишет access_log только в masked-формате|' /etc/nginx/nginx.conf

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY docker-entrypoint.sh /usr/local/bin/office-entrypoint.sh
RUN chmod +x /usr/local/bin/office-entrypoint.sh

COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80 443

ENTRYPOINT ["/usr/local/bin/office-entrypoint.sh"]

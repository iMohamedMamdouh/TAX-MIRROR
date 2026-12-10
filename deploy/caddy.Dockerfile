# Production web image: the React app built to static files, served by Caddy (automatic HTTPS).
# Built from the repository root (see docker-compose.prod.yml); .dockerignore keeps the context small.
FROM node:22-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM caddy:2-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv/frontend

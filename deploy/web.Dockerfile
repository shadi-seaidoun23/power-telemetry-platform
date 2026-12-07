# syntax=docker/dockerfile:1
# The dashboard: built with Node, served as static files by nginx, which also
# forwards /v1 to the API so the page and the API share one origin.
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.29-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html

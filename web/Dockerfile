# 화면: Node로 빌드하고, 결과(HTML·JS·CSS)만 nginx 이미지에 담는다. 실행 이미지에는 Node가 없다.
FROM node:24-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.29-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html

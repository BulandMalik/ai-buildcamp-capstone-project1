# Stage 1 (build): Node installs dependencies and runs `vite build` to produce dist/.
# This stage is discarded after the build; none of it ships in the final image.
FROM node:22-alpine AS build
WORKDIR /web
# Copy the manifests first, so the npm ci layer is cached until dependencies change.
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

# Stage 2 (runtime): nginx serves the static files and proxies /api. The final image
# contains only nginx, nginx.conf and dist/, with no Node or source code.
FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html

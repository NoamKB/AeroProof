# The AeroProof web UI: Next.js in standalone mode (a minimal server.js with only the files it
# needs), so the runtime image has no dev dependencies and no npm.

FROM node:22-alpine AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
# Dependencies first: this layer is cached until package.json or package-lock.json changes.
# npm ci: exactly the lockfile, fails if it is out of date
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
# standalone holds server.js and the traced node_modules; the static assets are copied beside it
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
USER node
EXPOSE 3000
CMD ["node", "server.js"]

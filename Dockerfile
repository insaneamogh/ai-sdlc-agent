FROM node:22-slim AS ui
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci
COPY ui/ ./
RUN npm run build
# Typescript 7 has no tsserver, which the language server talks to.
RUN npm install -g typescript@5 typescript-language-server@5

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends git bubblewrap libstdc++6 make && rm -rf /var/lib/apt/lists/*
# Node, so that the agent can test JavaScript projects too
COPY --from=ui /usr/local/bin/node /usr/local/bin/node
COPY --from=ui /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN cd /usr/local/bin && ln -s ../lib/node_modules/npm/bin/npm-cli.js npm && ln -s ../lib/node_modules/npm/bin/npx-cli.js npx \
 && ln -s ../lib/node_modules/typescript/bin/tsc tsc && ln -s ../lib/node_modules/typescript-language-server/lib/cli.mjs typescript-language-server
WORKDIR /srv
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ app/
COPY data/ data/
COPY --from=ui /ui/dist ui/dist
RUN useradd --create-home agent && mkdir /data && chown agent /data
USER agent
ENV DATA_DIR=/data
EXPOSE 8001
HEALTHCHECK CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('PORT', 8001)}/health\", timeout=5)"]
# Hosting services choose the port through PORT.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001}"]

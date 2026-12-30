# Optional: a normal install is simpler, because a container sees only the folders you mount.
FROM node:22-slim AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
COPY --from=web /app/src/memory_os/static src/memory_os/static
RUN pip install --no-cache-dir . && useradd --create-home app && mkdir /data && chown app /data
USER app
ENV MEMORY_OS_HOME=/data/index HF_HOME=/data/models
VOLUME /data
EXPOSE 8765
ENTRYPOINT ["memory-os"]
# 0.0.0.0 is inside the container; publish it to this computer only: -p 127.0.0.1:8765:8765
CMD ["serve", "--host", "0.0.0.0", "--no-open"]

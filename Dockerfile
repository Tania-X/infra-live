# 一个镜像，两种用法：
#   docker run --rm infra-live plan          # 命令行
#   docker run --rm -p 8000:8000 infra-live serve --host 0.0.0.0   # 服务

# 默认用官方镜像；国内拉不动时可以换源：
#   docker build --build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.12-slim .
ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 先装包：只要 pyproject 和源码没变，这一层就命中缓存
COPY pyproject.toml README.md LICENSE ./
COPY infra_live ./infra_live
RUN pip install ".[service,aliyun]"

# 不用 root 跑（先建用户，后面 COPY 才能指定属主）
RUN useradd --create-home --uid 10001 app

# 演示用的期望状态和快照也放进来，镜像开箱就能跑 `infra-live plan`。
# 实际使用时用卷挂载覆盖（见 compose.yaml）。
COPY --chown=app:app envs ./envs
COPY --chown=app:app current.json ./

USER app

ENTRYPOINT ["infra-live"]
CMD ["--help"]

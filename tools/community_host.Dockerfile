FROM python:3.13-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libegl1 libgl1 libglib2.0-0 libxkbcommon0 libdbus-1-3 libmpv2 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
ENV QT_QPA_PLATFORM=offscreen DDM_NO_SAVE=1 DDM_CHECK_MODE=offline HOME=/tmp PYTHONUTF8=1
WORKDIR /tmp
USER 65534:65534
ENTRYPOINT ["timeout", "-k", "5", "45", "python", "-IB", "/input/probe.py", "/input/ce", "/input/plugin.zip"]

FROM python:3.11-slim

# Java for LanguageTool; libgomp for torch.
RUN apt-get update && apt-get install -y --no-install-recommends \
        openjdk-17-jre-headless libgomp1 && \
    rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/home/user/hf \
    DATA_DIR=/home/user/data

WORKDIR /home/user/app
COPY --chown=user requirements.txt .
RUN pip install --user -r requirements.txt

COPY --chown=user engine ./engine
COPY --chown=user app ./app

USER user
EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port 7860"]

FROM python:3.13-slim

WORKDIR /srv
COPY requirements-runtime.txt requirements-ml.txt ./
# The CPU build of PyTorch avoids several GB of GPU libraries.
RUN pip install --no-cache-dir torch==2.16.0 --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -r requirements-runtime.txt -r requirements-ml.txt

RUN useradd --create-home lazy && mkdir /data && chown lazy /data
ENV LAZY_DATA_DIR=/data HF_HOME=/data/models HF_HUB_DISABLE_TELEMETRY=1 PYTHONUNBUFFERED=1
COPY app ./app
COPY evaluation ./evaluation
USER lazy
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000"]

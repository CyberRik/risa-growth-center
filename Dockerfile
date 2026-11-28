FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 DB_PATH=/app/var/app.db
RUN useradd -m -u 1000 user
WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
COPY data ./data
COPY strategy/model.py ./strategy/model.py
COPY strategy/out/benchmarks.json ./strategy/out/benchmarks.json
RUN pip install --upgrade pip && pip install . && mkdir -p /app/var && chown -R user /app
USER user
EXPOSE 7860
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]

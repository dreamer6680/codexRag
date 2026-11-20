FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# Slow or flaky PyPI: override with --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --no-cache-dir --retries 5 --timeout 60 --index-url "$PIP_INDEX_URL" -r requirements.txt
COPY app ./app
COPY migrations ./migrations
EXPOSE 8001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]

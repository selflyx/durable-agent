FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml ./
COPY durable_agent ./durable_agent
RUN pip install --no-cache-dir .
CMD ["uvicorn","durable_agent.api:app","--host","0.0.0.0","--port","8000"]

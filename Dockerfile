# Pinned Python 3.13 slim base image; release builds must verify registry manifest digest via docker buildx imagetools
FROM python:3.13.18-slim-bookworm
WORKDIR /srv
COPY requirements.lock ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home appuser
COPY app ./app
USER 10001:10001
ENV HOST=0.0.0.0 PORT=8080 PYTHONUNBUFFERED=1 APP_ENV=container
EXPOSE 8080
CMD ["uvicorn", "app.asgi:app", "--factory", "--host", "0.0.0.0", "--port", "8080"]

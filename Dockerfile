FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080

WORKDIR /app

# Install Python dependencies first to make image rebuilds faster.
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copy the application source, then run it as an unprivileged user.
COPY . .
RUN useradd --system --uid 10001 --create-home appuser \
    && mkdir -p /app/instance \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

# PORT is supplied by Railway; gunicorn.conf.py reads PORT and the other settings.
CMD ["gunicorn", "-c", "gunicorn.conf.py", "app:app"]

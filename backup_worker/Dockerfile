# Keep this PostgreSQL client major aligned with the Railway PostgreSQL server.
ARG POSTGRES_MAJOR=18
FROM postgres:${POSTGRES_MAJOR}-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY backup_worker.py ./backup_worker.py
COPY restore_offsite_backup.py ./restore_offsite_backup.py
RUN chown -R postgres:postgres /app /opt/venv
USER postgres
CMD ["python", "backup_worker.py"]

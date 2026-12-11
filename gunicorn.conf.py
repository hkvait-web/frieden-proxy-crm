"""Gunicorn settings read from environment variables in Python.

Reading the values here (instead of using ${VAR:-default} in the start command)
means the app starts correctly whether the host runs the command through a
shell or not, which is what broke the first Railway deploy.
"""
import os


def _int(name, default):
    try:
        return max(1, int(os.getenv(name, default)))
    except (TypeError, ValueError):
        return default


bind = f"0.0.0.0:{_int('PORT', 8080)}"
workers = _int("WEB_CONCURRENCY", 1)
threads = _int("GUNICORN_THREADS", 4)
timeout = 120
accesslog = "-"
errorlog = "-"

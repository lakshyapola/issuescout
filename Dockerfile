FROM python:3.14-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

# Installed before the code is copied, so code changes rebuild quickly.
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt

COPY *.py schema.sql ./
COPY static ./static

# Don't run as the administrator user.
RUN useradd --no-create-home app
USER app

CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]

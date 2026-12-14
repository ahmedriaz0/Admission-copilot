FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# collectstatic needs settings to import; these throwaway values exist only for this build step
RUN DJANGO_SECRET_KEY=build FIELD_ENCRYPTION_KEY=$(python -c "import base64;print(base64.b64encode(bytes(32)).decode())") \
    python manage.py collectstatic --noinput
RUN useradd -r app && mkdir -p /app/private_storage && chown -R app /app
USER app
EXPOSE 8000
CMD ["gunicorn", "config.wsgi", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-"]

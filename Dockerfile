# Базовый образ Python
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings

# Рабочая директория в контейнере
WORKDIR /app

# Зависимости устанавливаем отдельным слоем — быстрее пересборка
COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-cache-dir -r requirements.txt

# Остальные файлы проекта
COPY . .

# Сборка статических файлов (если используется Django)
RUN python manage.py collectstatic --noinput || true

# Порт приложения
EXPOSE 8000

# Healthcheck для мониторинга
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/')" || exit 1

# Production-сервер
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--threads", "2"]
# Production-сервер
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000"]

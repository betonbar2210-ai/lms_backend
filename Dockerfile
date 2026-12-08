# Базовый образ Python
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Рабочая директория в контейнере
WORKDIR /app

# Зависимости устанавливаем отдельным слоем — быстрее пересборка
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Остальные файлы проекта
COPY . .

# Порт приложения
EXPOSE 8000

# Production-сервер
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000"]

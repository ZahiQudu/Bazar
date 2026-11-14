FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .

ENV PORT=5002 \
    DATA_DIR=/app/data \
    CATALOG_URL=http://catalog:5001 \
    PYTHONUNBUFFERED=1
EXPOSE 5002
CMD ["python", "app.py"]

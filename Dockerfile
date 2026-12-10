FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 HOTEL_DATA_DIR=/data TZ=Asia/Tbilisi
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
VOLUME /data
EXPOSE 8000
CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:8000", "app:app"]

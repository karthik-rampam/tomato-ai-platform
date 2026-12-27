FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m tomato && mkdir /data && chown tomato /data
COPY *.py index.html demo.html ./
RUN python encoder_setup.py
USER tomato
ENV HOST=0.0.0.0 DB=/data/tomato.db
EXPOSE 8080
CMD ["python","main.py"]

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tzdata libpango-1.0-0 libpangoft2-1.0-0 libcairo2 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 -m 0700 /state/db
WORKDIR /app
COPY web/requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY pinglog_db.py monitoring.py ./
COPY scripts/backup.py /app/backup.py
COPY web/*.py web/
COPY web/static web/static
COPY web/templates web/templates
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
USER 10001:10001
EXPOSE 3000
CMD ["python","-m","web.app"]

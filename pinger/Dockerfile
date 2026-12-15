FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends iputils-ping libcap2-bin bind9-dnsutils traceroute tzdata \
    && (setcap -r /usr/bin/ping || test -z "$(getcap /usr/bin/ping)") \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 -m 0700 /state/db
WORKDIR /app
COPY pinglog_db.py monitoring.py ./
COPY pinger/*.py pinger/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["python", "-m", "pinger.pinger"]

FROM ghcr.io/home-assistant/base-python:3.12-alpine3.23

RUN apk add --no-cache net-snmp-tools

WORKDIR /app

COPY requirements.txt /app/
RUN pip3 install --no-cache-dir -r requirements.txt

COPY quido-mqtt.py /app/
COPY run.sh /run.sh
RUN chmod +x /run.sh

CMD ["/run.sh"]

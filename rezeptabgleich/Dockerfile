# Basis-Image laut HA-Doku "Build the container image"; Tag steht in der Build-Matrix
# von github.com/home-assistant/docker-base (python 3.14, alpine 3.24).
FROM ghcr.io/home-assistant/base-python:3.14-alpine3.24

WORKDIR /opt/rezeptabgleich
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY rezeptabgleich ./rezeptabgleich
COPY run.sh /
RUN chmod a+x /run.sh

CMD [ "/run.sh" ]

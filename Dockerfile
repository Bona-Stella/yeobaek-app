FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 READER_REQUIRE_NON_ROOT=1
WORKDIR /srv/reader
COPY requirements.txt .
RUN pip install --no-cache-dir --no-deps -r requirements.txt
COPY app ./app
USER 1000:1000
EXPOSE 8080
CMD ["python", "-m", "app"]

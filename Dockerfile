FROM python:3.13-alpine@sha256:8451adc2cf05f2fb0c76ef80e3a9f9b6866b1d20137f6d39e9dc955c41cb7f56
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 READER_REQUIRE_NON_ROOT=1
WORKDIR /srv/reader
COPY requirements.txt .
# Alpine 3.25 fixes CVE-2026-124747 in BusyBox 1.38.0-r12.
# watchdog has no musllinux wheel; build its hash-locked source with pinned setuptools.
RUN apk add --no-cache --upgrade sqlite-libs \
    'busybox>=1.38.0-r12' 'busybox-binsh>=1.38.0-r12' 'ssl_client>=1.38.0-r12' \
    && printf '%s\n' 'setuptools==84.2.1 --hash=sha256:ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2' > /tmp/build.txt \
    && pip install --no-cache-dir --require-hashes --no-deps -r /tmp/build.txt \
    && pip install --no-cache-dir --require-hashes --no-deps --no-build-isolation \
        --only-binary=:all: --no-binary watchdog -r requirements.txt \
    && python -m pip uninstall --yes setuptools pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip /tmp/build.txt
COPY app ./app
COPY app/deployment.json /app/deployment.json
USER 1000:1000
EXPOSE 8080
CMD ["python", "-m", "app"]

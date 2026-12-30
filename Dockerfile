FROM python:3.12-slim AS app

# Show logs immediately instead of buffering them.
ENV PYTHONUNBUFFERED=1

WORKDIR /srv

# Install libraries before copying the code, so that a code change
# does not make Docker download every library again.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini logging.json ./
COPY migrations ./migrations
COPY fakes ./fakes
COPY app ./app

# Our own request log replaces uvicorn's, so its access log is off.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "3", \
     "--log-config", "logging.json", "--no-access-log"]

# The same image plus the test tools. Used only by the "tests" service.
FROM app AS tests
COPY requirements-dev.txt pytest.ini ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY tests ./tests
CMD ["pytest", "-q"]

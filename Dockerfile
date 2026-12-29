FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

WORKDIR /app

COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir --no-deps -r requirements.txt && pip check

COPY . .

ENV FLASK_APP=app
ENV FLASK_ENV=production

# Default command - kann in docker-compose.yml überschrieben werden
CMD python migrate.py && gunicorn --preload --config gunicorn.conf.py "app:create_app()"

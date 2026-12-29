FROM python:3.10-slim@sha256:6ff506466f8b1e981719b468cc0023b8ef000b983cdec0eafe119d01f379e31d

WORKDIR /app

COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir --no-deps -r requirements.txt && pip check

COPY . .

ENV FLASK_APP=app
ENV FLASK_ENV=production

# Default command - kann in docker-compose.yml überschrieben werden
CMD python migrate.py && gunicorn --preload --config gunicorn.conf.py "app:create_app()"

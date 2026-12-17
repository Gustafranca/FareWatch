# dbt job runner. Built from python:3.12-slim + PyPI so it needs no other registry.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DBT_PROFILES_DIR=/usr/app/dbt
# dbt-core pinned below 1.12: 1.12 downloads an extra parser wheel from GitHub at install time.
RUN pip install --no-cache-dir dbt-core==1.11.17 dbt-postgres==1.11.0
WORKDIR /usr/app/dbt
COPY . /usr/app/dbt
CMD ["python", "/usr/app/dbt/runner.py"]

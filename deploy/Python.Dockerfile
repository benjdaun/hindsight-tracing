FROM python:3.12-slim-bookworm AS build
RUN apt-get update && apt-get install --no-install-recommends -y gcc libc6-dev
COPY client /client
RUN pip wheel --no-deps --wheel-dir /wheels /client

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /demo
COPY demo/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=build /wheels /wheels
RUN pip install --no-deps --no-cache-dir /wheels/*.whl
COPY demo/app.py .
USER 10001:10001
ENTRYPOINT ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM python:3.11-slim

WORKDIR /app

# Resolver dependencias sólo desde el lock antes de copiar código mutable.
COPY pyproject.toml uv.lock /app/
RUN pip install --no-cache-dir uv==0.11.23 \
    && uv sync --frozen --no-dev --no-install-project

COPY app /app/app
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

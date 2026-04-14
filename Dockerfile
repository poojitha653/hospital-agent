FROM python:3.11-slim

WORKDIR /app

# Install dependencies first (Docker layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Seed the database on first boot (creates tables + sample doctors/patients)
RUN python scripts/seed_data.py || true

# Expose port (Railway/Render inject $PORT at runtime)
EXPOSE 8000

# Start with uvicorn, binding to $PORT if set (cloud) else 8000 (local)
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]

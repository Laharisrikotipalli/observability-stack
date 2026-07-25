FROM python:3.12-slim

WORKDIR /app

# Run as non-root for better security posture
RUN addgroup --system app && adduser --system --ingroup app app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .

USER app

EXPOSE 5000

CMD ["python", "app.py"]

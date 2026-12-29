FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

# Print logs right away instead of buffering them.
ENV PYTHONUNBUFFERED=1
# Turkish time (UTC+3) in the request log; the sign is reversed in this format.
ENV TZ=TRT-3
WORKDIR /app

# Dependencies first: this layer is rebuilt only when requirements.txt changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY agent.py server.py chat.py desk.py approvals.py tracing.py chat.html approvals.html ./
COPY flows/ flows/

# Not root. A number, so Kubernetes can check it (runAsNonRoot).
USER 10001
EXPOSE 8080
# Keep idle connections longer than the default 5 seconds: a tunnel in between drops them badly.
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8080", "--timeout-keep-alive", "75"]

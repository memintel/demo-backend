FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY common ./common
COPY gateway ./gateway
COPY fixtures.py app.py ./

# The decrypted-in-memory slice is never written to disk by this app —
# only the encrypted release file lives here, mounted at deploy time.
# See DEPLOY-GUIDE.md for how it gets onto this image's host.
ENV MEMINTEL_STATE_DIR=/data/memintel
ENV MEMINTEL_RELEASE_PATH=/data/release.enc
VOLUME ["/data"]

EXPOSE 8000

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]

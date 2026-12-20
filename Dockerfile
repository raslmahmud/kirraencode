FROM python:3.12-alpine

# openssh-client lets the dashboard read worker logs over SSH.
RUN apk add --no-cache openssh-client \
 && adduser -D -h /app kirra

WORKDIR /app
COPY app.py config.example.json ./
COPY scripts ./scripts
RUN chown -R kirra:kirra /app

USER kirra
EXPOSE 8765
# Mount your config.json and SSH key:
#   -v ./config.json:/app/config.json:ro
#   -v ~/.ssh/id_ed25519:/app/.ssh/id_ed25519:ro
CMD ["python3", "app.py", "--port", "8765"]

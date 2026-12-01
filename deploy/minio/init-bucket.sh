#!/bin/sh
set -eu

# Initialize a strictly private MinIO bucket (zero anonymous/public access)
until mc alias set local "$MINIO_ENDPOINT" "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null 2>&1; do
  echo "Waiting for MinIO at $MINIO_ENDPOINT..."
  sleep 2
done

mc mb --ignore-existing "local/$S3_BUCKET"
mc anonymous set none "local/$S3_BUCKET"
echo "Initialized private bucket: $S3_BUCKET"

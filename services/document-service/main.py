"""Bank policy documents in Azure Blob Storage (ADMIN only). This service owns the Blob container."""
import datetime as dt
import os
import re

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import BlobServiceClient, ContentSettings
from fastapi import Depends, File, UploadFile
from fastapi.responses import Response

from common import User, admin_user, create_app, fail, log

CONTAINER = os.getenv("AZURE_STORAGE_CONTAINER", "bank-policies")
MAX_BYTES = int(os.getenv("MAX_DOCUMENT_BYTES", str(10 * 1024 * 1024)))
TYPES = {".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,150}$")

_container = None


def blobs():
    """Container client, created lazily so a bad/missing connection string gives a clear 503, not a crash loop."""
    global _container
    if _container is None:
        try:
            c = BlobServiceClient.from_connection_string(
                os.getenv("AZURE_STORAGE_CONNECTION_STRING", "")).get_container_client(CONTAINER)
            try:
                c.create_container()
                log.info("created blob container %s", CONTAINER)
            except ResourceExistsError:
                pass
            _container = c
        except Exception as e:
            log.error("blob storage unavailable: %s", e)
            fail(503, "BLOB_STORAGE_UNAVAILABLE", "Azure Blob Storage is not reachable; check AZURE_STORAGE_* settings")
    return _container


app = create_app("document-service")


def check_name(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    if not SAFE_NAME.match(name) or ext not in TYPES:
        fail(400, "INVALID_DOCUMENT_NAME", "Use letters, digits, . _ - and a .pdf, .docx or .txt extension")
    return ext


@app.post("/documents", status_code=201)
def upload(file: UploadFile = File(...), user: User = Depends(admin_user)):
    name = os.path.basename(file.filename or "")
    ext = check_name(name)
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        fail(413, "DOCUMENT_TOO_LARGE", f"Maximum size is {MAX_BYTES} bytes")
    if not data:
        fail(400, "EMPTY_DOCUMENT", "File is empty")
    blob = blobs().upload_blob(
        name, data, overwrite=True, content_settings=ContentSettings(content_type=TYPES[ext]),
        metadata={"uploaded_by": user.id, "uploaded_at": dt.datetime.now(dt.timezone.utc).isoformat()})
    log.info("uploaded %s (%d bytes) to %s", name, len(data), CONTAINER)
    return {"name": name, "container": CONTAINER, "size": len(data),
            "etag": blob.get_blob_properties().etag.strip('"')}


@app.get("/documents")
def list_documents(_: User = Depends(admin_user)):
    return [{"name": b.name, "size": b.size, "etag": b.etag.strip('"'), "last_modified": b.last_modified,
             "content_type": b.content_settings.content_type, "metadata": b.metadata}
            for b in blobs().list_blobs(include=["metadata"])]


@app.get("/documents/{name}")
def fetch(name: str, _: User = Depends(admin_user)):
    check_name(name)
    try:
        data = blobs().download_blob(name).readall()
    except ResourceNotFoundError:
        fail(404, "DOCUMENT_NOT_FOUND", f"{name} not found")
    return Response(content=data, media_type=TYPES[os.path.splitext(name)[1].lower()])


@app.delete("/documents/{name}", status_code=204)
def delete(name: str, _: User = Depends(admin_user)):
    check_name(name)
    try:
        blobs().delete_blob(name)
    except ResourceNotFoundError:
        fail(404, "DOCUMENT_NOT_FOUND", f"{name} not found")
    log.info("deleted %s; run POST /ai/ingest to remove its chunks", name)
    return Response(status_code=204)

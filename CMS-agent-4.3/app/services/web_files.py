from urllib.parse import quote

from fastapi.responses import Response

MIME = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "zip": "application/zip", "jsonl": "application/x-ndjson", "png": "image/png",
}


def download_bytes(data, filename):
    mime = MIME.get(filename.rsplit(".", 1)[-1], "application/octet-stream")
    return Response(data, media_type=mime, headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename)})

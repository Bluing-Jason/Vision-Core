"""Single byte-range media delivery independent of the Starlette version."""
import os
import re
from email.utils import formatdate, parsedate_to_datetime

from fastapi.responses import Response, StreamingResponse


def file_response(path, request, media_type="video/mp4", filename=None, download=False):
    stat = os.stat(path)
    size = stat.st_size
    modified = formatdate(stat.st_mtime, usegmt=True)
    etag = '"%x-%x"' % (stat.st_mtime_ns, size)
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store",
               "X-Content-Type-Options": "nosniff", "Last-Modified": modified, "ETag": etag,
               "Content-Security-Policy": "default-src 'none'"}
    if filename:
        # Only generated ASCII names are supplied by the authenticated routes.
        headers["Content-Disposition"] = ('attachment' if download else 'inline') + '; filename="' + filename + '"'
    start, end, status = 0, size - 1, 200
    value = request.headers.get("range", "").strip()
    if_range = request.headers.get("if-range")
    if value and if_range:
        matches = if_range == etag
        if not matches and not if_range.startswith(('"', 'W/')):
            try:
                matches = parsedate_to_datetime(if_range).timestamp() >= int(stat.st_mtime)
            except (TypeError, ValueError, OverflowError):
                pass
        if not matches:
            value = ""
    # Multiple ranges are valid HTTP but optional; respond with the whole file.
    if value and "," not in value:
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", value, re.I)
        valid = bool(match and (match[1] or match[2]) and size)
        if valid:
            try:
                if match[1]:
                    start = int(match[1])
                    end = min(int(match[2]), size - 1) if match[2] else size - 1
                else:
                    suffix = int(match[2])
                    valid = suffix > 0
                    start = max(0, size - suffix)
                valid = valid and start <= end and start < size
            except ValueError:
                valid = False
        if not valid:
            headers.update({"Content-Range": "bytes */%d" % size, "Content-Length": "0"})
            return Response(status_code=416, headers=headers, media_type=media_type)
        status = 206
        headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
    headers["Content-Length"] = str(max(0, end - start + 1))
    if request.method == "HEAD":
        return Response(status_code=status, headers=headers, media_type=media_type)

    def chunks():
        with open(path, "rb") as stream:
            stream.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(chunks(), status_code=status, headers=headers, media_type=media_type)

"""Request parsers for the chat endpoints."""

import io

from django.conf import settings

from rest_framework import exceptions, parsers, status


class RequestBodyTooLarge(exceptions.APIException):
    """The request body is over the size the endpoint accepts."""

    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_detail = "Request body too large."
    default_code = "request_body_too_large"


class SizeLimitedJSONParser(parsers.BaseParser):
    """JSON parser that refuses bodies over `CHAT_REQUEST_MAX_BODY_SIZE` bytes.

    Not a `JSONParser` subclass: DRF hands those `request.body`, which applies
    Django's `DATA_UPLOAD_MAX_MEMORY_SIZE` (2.5 MB by default) before this cap.
    Other parsers get the raw request stream. Reading at most one byte past the
    limit bounds memory whatever `Content-Length` says, chunked bodies included.
    """

    media_type = "application/json"

    def parse(self, stream, media_type=None, parser_context=None):
        limit = settings.CHAT_REQUEST_MAX_BODY_SIZE
        body = stream.read(limit + 1)
        if len(body) > limit:
            raise RequestBodyTooLarge()
        return parsers.JSONParser().parse(io.BytesIO(body), media_type, parser_context)

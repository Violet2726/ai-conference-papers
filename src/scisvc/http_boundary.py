"""Normalize errors, enforce browser consent boundaries and document response types."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from scisvc.config import Settings
from scisvc.errors import ServiceError
from scisvc.models import (
    Problem,
)

MAX_JSON = 160 * 1024
PROBLEMS = {
    status: {"model": Problem, "description": "Actionable problem details"}
    for status in (400, 401, 403, 404, 405, 408, 409, 410, 413, 422, 429, 500, 502, 503, 504, 507)
}


class TranslationAPI(FastAPI):
    def openapi(self) -> dict:
        # FastAPI registers a model component for every declared problem response
        # and uses the route's normal JSON media type by default.
        if self.openapi_schema is not None:
            return self.openapi_schema
        schema = super().openapi()
        for path, routes in schema["paths"].items():
            for operation in routes.values():
                for status, response in operation["responses"].items():
                    content = response.get("content", {})
                    common = content.get("application/json", {}).get("schema", {})
                    if common.get("$ref") == "#/components/schemas/Problem":
                        content["application/problem+json"] = content.pop("application/json")
                    headers = response.setdefault("headers", {})
                    headers["X-Request-ID"] = {"schema": {"type": "string", "format": "uuid"}}
                    if status == "202":
                        headers.update(
                            {
                                "Location": {
                                    "schema": {"type": "string", "format": "uri-reference"}
                                },
                                "Retry-After": {"schema": {"type": "integer", "minimum": 1}},
                            }
                        )
                    if status == "200" and "/artifacts/" in path:
                        headers["X-Content-SHA256"] = {
                            "schema": {"type": "string", "pattern": "^[a-f0-9]{64}$"}
                        }
        return schema


def _unique_fields(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON member")
    return result


def _invalid_constant(_value):
    raise ValueError("Nonfinite number")


def _problem(request: Request, code: str, title: str, status: int) -> JSONResponse:
    action = {
        401: "authenticate",
        403: "check_policy",
        404: "check_resource",
        409: "review_request",
        410: "review_receipt",
        413: "reduce_input",
        422: "correct_request",
        429: "retry_later",
        503: "check_capabilities",
        507: "free_storage",
    }.get(status, "check_receipt")
    body = Problem(
        status=status,
        code=code,
        title=title,
        request_id=getattr(request.state, "request_id", str(uuid4())),
        action=action,
        retryable=status in (429, 503),
    )
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
    return JSONResponse(
        body.model_dump(),
        status_code=status,
        media_type="application/problem+json",
        headers={**headers, "Cache-Control": "no-store", "X-Request-ID": body.request_id},
    )


def install_boundaries(app: FastAPI, settings: Settings) -> None:
    @app.middleware("http")
    async def boundaries(request: Request, call_next):
        request.state.request_id = str(uuid4())
        try:
            origin = request.headers.get("origin")
            if "x-provider-key" in request.headers and (
                request.url.path != "/v1/translations" or request.method != "POST"
            ):
                return _problem(
                    request, "INVALID_HEADER", "Do not attach a provider key here.", 400
                )
            if origin is not None and origin not in settings.cors_origin_list:
                return _problem(
                    request, "ORIGIN_DENIED", "This origin is not on the service allowlist.", 403
                )
            for name in (
                "authorization",
                "idempotency-key",
                "x-provider-key",
                "x-rights-confirmed",
                "content-length",
                "content-type",
                "origin",
            ):
                if len(request.headers.getlist(name)) > 1:
                    return _problem(
                        request, "INVALID_HEADER", "Use one value per request header.", 400
                    )
            if request.method == "POST" and request.url.path == "/v1/translations":
                if (
                    request.headers.get("content-type", "").split(";")[0].lower()
                    != "application/json"
                ):
                    return _problem(
                        request, "INVALID_CONTENT_TYPE", "Send a JSON translation request.", 400
                    )
                raw_length = request.headers.get("content-length", "")
                if not raw_length.isdecimal() or len(raw_length) > 9 or int(raw_length) > MAX_JSON:
                    return _problem(
                        request,
                        "REQUEST_TOO_LARGE",
                        "Send a bounded JSON request with a content length.",
                        413,
                    )
                async with asyncio.timeout(30):
                    body = await request.body()
                if len(body) != int(raw_length):
                    return _problem(request, "INVALID_LENGTH", "Check request length.", 400)
                try:
                    json.loads(
                        body.decode("utf-8"),
                        object_pairs_hook=_unique_fields,
                        parse_constant=_invalid_constant,
                    )
                except (ValueError, RecursionError):
                    return _problem(request, "INVALID_REQUEST", "Send unambiguous UTF-8 JSON.", 422)
            response = await call_next(request)
        except ClientDisconnect:
            return _problem(request, "CLIENT_DISCONNECTED", "Check the operation receipt.", 400)
        except TimeoutError:
            return _problem(request, "REQUEST_TIMEOUT", "Check the operation receipt.", 408)
        except Exception:
            return _problem(
                request, "SERVICE_ERROR", "The service could not process this request.", 500
            )
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "X-Request-ID": request.state.request_id,
            }
        )
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "X-Provider-Key",
            "X-Rights-Confirmed",
        ],
        expose_headers=[
            "X-Request-ID",
            "Location",
            "Retry-After",
            "Content-Disposition",
            "X-Content-SHA256",
        ],
        max_age=600,
    )

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, error: ServiceError):
        return _problem(request, error.code, error.message, error.status_code)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        # Validation errors include private input and arbitrary extra field names.
        # Match only the public schema paths and return fixed recovery instructions.
        fields = {
            tuple(issue["loc"][:3]) for issue in error.errors() if len(issue.get("loc", ())) >= 3
        }
        if ("body", "pdf", "pages") in fields:
            return _problem(
                request,
                "INVALID_PAGE_RANGE",
                "Select one or two consecutive pages starting at 1 or later, or use 'all'.",
                422,
            )
        if fields.intersection({("body", "pdf", "limits"), ("body", "summary", "limits")}):
            return _problem(
                request,
                "INVALID_LIMITS",
                "Set requests, input_tokens, output_tokens, seconds and optional max_cost_usd.",
                422,
            )
        return _problem(
            request, "INVALID_REQUEST", "Check the request fields, permissions and limits.", 422
        )

    @app.exception_handler(HTTPException)
    async def route_error(request: Request, error: HTTPException):
        return _problem(
            request, "HTTP_ERROR", "The requested operation is unavailable.", error.status_code
        )

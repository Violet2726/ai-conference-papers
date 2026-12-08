from dataclasses import dataclass


@dataclass(slots=True)
class ServiceError(Exception):
    code: str
    message: str
    status_code: int = 400

    def __str__(self) -> str:
        return self.message


def classify_provider_error(exc: Exception) -> ServiceError:
    import openai

    if isinstance(exc, openai.AuthenticationError):
        return ServiceError(
            "PROVIDER_AUTHENTICATION_FAILED", "The provider rejected the API key.", 422
        )
    if isinstance(exc, openai.RateLimitError):
        return ServiceError("PROVIDER_RATE_LIMITED", "The provider rate limited this request.", 429)
    if isinstance(exc, openai.APITimeoutError):
        return ServiceError(
            "PROVIDER_TIMEOUT", "The provider did not respond before the timeout.", 504
        )
    if isinstance(exc, openai.APIConnectionError):
        return ServiceError("PROVIDER_UNREACHABLE", "The provider could not be reached.", 502)
    if isinstance(exc, openai.BadRequestError):
        return ServiceError(
            "PROVIDER_REQUEST_REJECTED", "The provider rejected the request or model.", 422
        )
    if isinstance(exc, openai.APIStatusError):
        return ServiceError("PROVIDER_ERROR", "The provider returned an error response.", 502)
    return ServiceError("PROVIDER_ERROR", "The provider request failed.", 502)

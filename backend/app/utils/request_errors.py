import requests


def describe_request_error(error: requests.RequestException) -> str:
    # never use str(error): it includes the full url, and mapbox urls carry the access token
    if error.response is not None:
        return f"HTTP {error.response.status_code}"
    return type(error).__name__

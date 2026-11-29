from rest_framework.exceptions import AuthenticationFailed, NotAuthenticated
from rest_framework.views import exception_handler
from rest_framework_simplejwt.exceptions import InvalidToken


def nexa_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None
    request = context.get("request") if context else None
    phase = getattr(request, "_nexa_auth_phase", None)
    if phase == "before-handler" and isinstance(exc, (NotAuthenticated, AuthenticationFailed, InvalidToken)):
        response["X-Nexa-Auth-Phase"] = "before-handler"
    return response

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from apps.servicing.services import DomainError, PermissionDenied


def api_exception_handler(exc, context):
    """Turn business-rule errors from the service layer into clean HTTP errors."""
    if isinstance(exc, PermissionDenied):
        code = status.HTTP_404_NOT_FOUND if str(exc) == "Not found." else status.HTTP_403_FORBIDDEN
        return Response({"detail": str(exc)}, status=code)
    if isinstance(exc, DomainError):
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return exception_handler(exc, context)

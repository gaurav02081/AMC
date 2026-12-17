from rest_framework.permissions import SAFE_METHODS, BasePermission


class BelongsToOrganization(BasePermission):
    """Every API user must belong to an organization (tenant)."""

    message = "Your account is not linked to an organization."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.organization_id)


class ManagerWriteOrReadOnly(BasePermission):
    """Service users can read; only Admin/Manager can create, edit or delete."""

    def has_permission(self, request, view):
        return request.method in SAFE_METHODS or request.user.is_manager_or_admin

"""Role helpers and view decorators. All authorisation decisions are made server-side."""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse

from .models import UserProfile


def get_role(user):
    if not user or not user.is_authenticated:
        return None
    if user.is_superuser:
        return UserProfile.Role.ADMIN
    profile = getattr(user, "profile", None)
    return profile.role if profile else UserProfile.Role.SPECTATOR


def is_auction_admin(user):
    return get_role(user) == UserProfile.Role.ADMIN and user.is_active


def is_captain(user):
    return get_role(user) == UserProfile.Role.CAPTAIN and user.is_active


def _wants_json(request):
    return request.path.startswith("/api/") or request.headers.get("Accept", "").startswith("application/json")


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": "Authentication required."}, status=401)
            return redirect_to_login(request.get_full_path())
        if not is_auction_admin(request.user):
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": "Administrator access required."}, status=403)
            raise PermissionDenied("Administrator access required.")
        return view(request, *args, **kwargs)

    return wrapper

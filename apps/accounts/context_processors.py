from .permissions import get_role


def roles(request):
    role = get_role(getattr(request, "user", None))
    return {"user_role": role, "is_auction_admin": role == "admin"}

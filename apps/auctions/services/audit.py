import logging

from apps.accounts.ratelimit import client_ip

from ..models import ActionLog

logger = logging.getLogger("teambid")


def log(event, user, action, message="", member=None, team=None, amount=None, details=None, request=None):
    entry = ActionLog.objects.create(
        event=event, event_name=(event.name if event else "")[:150],
        user=user if (user is not None and getattr(user, "is_authenticated", False)) else None,
        action=action, member=member, team=team, amount=amount, message=message[:255], details=details or {},
        ip_address=client_ip(request) if request is not None else "")
    logger.info("action event=%s user=%s %s %s", getattr(event, "pk", None), getattr(user, "username", None),
                action, message)
    return entry

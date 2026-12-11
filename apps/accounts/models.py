from django.conf import settings
from django.db import models


class UserProfile(models.Model):
    """Role information attached to every Django user."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Auction Administrator"
        CAPTAIN = "captain", "Team Captain"
        SPECTATOR = "spectator", "Spectator"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.SPECTATOR, db_index=True)
    display_name = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    ui_theme = models.CharField(max_length=8, default="dark", choices=[("dark", "Dark"), ("light", "Light")])
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"

    @property
    def name(self):
        return self.display_name or self.user.get_full_name() or self.user.username

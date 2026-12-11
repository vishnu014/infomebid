from django.contrib import admin

from .models import ActionLog, AuctionEvent, Member, PointTransaction, Team


@admin.register(AuctionEvent)
class EventAdmin(admin.ModelAdmin):
    list_display = ("name", "initial_budget", "premium_threshold", "published", "created_at")


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ("name", "event", "captain_name", "capacity", "spent_points")
    readonly_fields = ("spent_points",)


@admin.register(Member)
class MemberAdmin(admin.ModelAdmin):
    list_display = ("member_code", "full_name", "event", "status", "team", "price", "is_premium")
    list_filter = ("event", "status", "is_premium")
    search_fields = ("member_code", "full_name")


class ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PointTransaction)
class TxAdmin(ReadOnly):
    list_display = ("created_at", "team", "kind", "amount", "available_after", "member")


@admin.register(ActionLog)
class LogAdmin(ReadOnly):
    list_display = ("created_at", "event_name", "user", "action", "message")
    list_filter = ("action",)

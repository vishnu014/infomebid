from django.urls import path

from . import views

app_name = "auctions"
P = "api/portal/<int:event_id>/"
urlpatterns = [
    path("portal/", views.portal, name="portal"),
    path("portal/<int:event_id>/", views.portal, name="portal_event"),
    path("live/", views.live_latest, name="live_latest"),
    path("live/<slug:slug>/", views.live, name="live"),
    path("api/live/<int:event_id>/state/", views.api_live_state, name="api_live_state"),
    path("api/portal/events/create/", views.api_event_create, name="api_event_create"),
    path(P + "state/", views.api_admin_state, name="api_admin_state"),
    path(P + "show/", views.api_show, name="api_show"),
    path(P + "clear/", views.api_clear, name="api_clear"),
    path(P + "assign/", views.api_assign, name="api_assign"),
    path(P + "shuffle/", views.api_shuffle, name="api_shuffle"),
    path(P + "undo/", views.api_undo, name="api_undo"),
    path(P + "unassign/", views.api_unassign, name="api_unassign"),
    path(P + "publish/", views.api_publish, name="api_publish"),
    path(P + "reset/", views.api_reset, name="api_reset"),
    path(P + "members/save/", views.api_member_save, name="api_member_save"),
    path(P + "members/delete/", views.api_member_delete, name="api_member_delete"),
    path(P + "import/template.xlsx", views.api_import_template, name="api_import_template"),
    path(P + "import/preview/", views.api_import_preview, name="api_import_preview"),
    path(P + "import/commit/", views.api_import_commit, name="api_import_commit"),
    path(P + "photos/", views.api_photos, name="api_photos"),
    path(P + "teams/balance/", views.api_team_balance, name="api_team_balance"),
    path(P + "teams/<int:team_id>/save/", views.api_team_save, name="api_team_save"),
    path(P + "settings/", views.api_settings, name="api_settings"),
    path(P + "delete/", views.api_event_delete, name="api_event_delete"),
    path(P + "export.xlsx", views.export_teams, name="export_teams"),
]

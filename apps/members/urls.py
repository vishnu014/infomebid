from django.urls import path

from . import views

app_name = "members"
urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("events/new/", views.event_create, name="event_create"),
    path("events/<int:event_id>/settings/", views.event_settings, name="settings"),
    path("events/<int:event_id>/delete/", views.event_delete, name="event_delete"),
    path("events/<int:event_id>/teams/", views.teams, name="teams"),
    path("events/<int:event_id>/teams/capacity/", views.team_capacity, name="team_capacity"),
    path("events/<int:event_id>/teams/<int:team_id>/", views.team_edit, name="team_edit"),
    path("events/<int:event_id>/members/", views.member_list, name="members"),
    path("events/<int:event_id>/members/add/", views.member_edit, name="member_add"),
    path("events/<int:event_id>/members/bulk/", views.member_bulk, name="member_bulk"),
    path("events/<int:event_id>/members/<int:member_id>/", views.member_edit, name="member_edit"),
    path("events/<int:event_id>/members/<int:member_id>/delete/", views.member_delete, name="member_delete"),
    path("events/<int:event_id>/import/", views.import_upload, name="import"),
    path("events/<int:event_id>/import/template.xlsx", views.import_template, name="import_template"),
    path("events/<int:event_id>/import/<int:batch_id>/", views.import_preview, name="import_preview"),
    path("events/<int:event_id>/photos/", views.photos_upload, name="photos"),
    path("events/<int:event_id>/history/", views.history, name="history"),
    path("events/<int:event_id>/allocation/", views.allocation, name="allocation"),
]

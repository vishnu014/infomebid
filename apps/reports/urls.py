from django.urls import path

from . import views

app_name = "reports"
urlpatterns = [
    path("<int:event_id>/", views.index, name="index"),
    path("<int:event_id>/export/<slug:kind>.xlsx", views.export, name="export"),
    path("<int:event_id>/print/<slug:kind>/", views.printable, name="print"),
]

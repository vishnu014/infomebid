from django.conf import settings
from django.db import models

from apps.auctions.models import AuctionEvent


class ImportBatch(models.Model):
    class Kind(models.TextChoices):
        EXCEL = "excel", "Excel member import"
        PHOTOS = "photos", "Bulk photo upload"

    class Status(models.TextChoices):
        PREVIEW = "preview", "Awaiting confirmation"
        COMMITTED = "committed", "Imported"
        DISCARDED = "discarded", "Discarded"
        FAILED = "failed", "Failed"

    event = models.ForeignKey(AuctionEvent, on_delete=models.CASCADE, related_name="import_batches")
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.EXCEL)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PREVIEW)
    original_filename = models.CharField(max_length=255, blank=True)
    file_sha256 = models.CharField(max_length=64, blank=True, db_index=True)
    staging_dir = models.CharField(max_length=255, blank=True)
    rows = models.JSONField(default=list, blank=True)
    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    invalid_rows = models.PositiveIntegerField(default=0)
    imported_rows = models.PositiveIntegerField(default=0)
    photos_matched = models.PositiveIntegerField(default=0)
    summary = models.JSONField(default=dict, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    committed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "import batches"

    def __str__(self):
        return f"{self.get_kind_display()} #{self.pk} ({self.status})"


class ImportError(models.Model):
    class Level(models.TextChoices):
        ERROR = "error", "Error"
        WARNING = "warning", "Warning"

    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="errors")
    row_number = models.PositiveIntegerField(null=True, blank=True)
    field = models.CharField(max_length=60, blank=True)
    level = models.CharField(max_length=8, choices=Level.choices, default=Level.ERROR)
    message = models.CharField(max_length=255)

    class Meta:
        ordering = ["row_number", "id"]

    def __str__(self):
        return f"Row {self.row_number}: {self.message}"

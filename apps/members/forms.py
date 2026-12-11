from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from apps.auctions.models import AuctionEvent, AuctionSettings, Member, Team

from .services.images import ALLOWED_EXTENSIONS


class StyledMixin:
    def _style(self):
        for name, field in self.fields.items():
            w = field.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault("class", "form-check-input")
            elif isinstance(w, forms.Select):
                w.attrs.setdefault("class", "form-select")
            else:
                w.attrs.setdefault("class", "form-control")


def validate_image_upload(f):
    if not f:
        return f
    if f.size > settings.MAX_PHOTO_UPLOAD_MB * 1024 * 1024:
        raise forms.ValidationError(f"Image must be smaller than {settings.MAX_PHOTO_UPLOAD_MB} MB.")
    if not any(f.name.lower().endswith(ext) for ext in ALLOWED_EXTENSIONS):
        raise forms.ValidationError("Allowed formats: JPG, PNG, WEBP, GIF, BMP.")
    return f


class EventCreateForm(StyledMixin, forms.Form):
    name = forms.CharField(max_length=150)
    team_count = forms.IntegerField(min_value=2, max_value=6, initial=3, label="Number of teams")
    expected_members = forms.IntegerField(min_value=1, max_value=2000, initial=47,
                                          label="Members to auction (excluding captains)")
    initial_budget = forms.IntegerField(min_value=1, initial=200, label="Budget per captain")
    smaller_team = forms.IntegerField(min_value=1, max_value=6, required=False, initial=3,
                                      label="Team that gets the smaller capacity (1-based)",
                                      help_text="Only matters when members don't divide evenly.")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class EventForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = AuctionEvent
        fields = ["name", "description", "venue", "scheduled_for", "spectator_access"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3}),
                   "scheduled_for": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["scheduled_for"].input_formats = ["%Y-%m-%dT%H:%M"]
        self._style()


LOCKED_AFTER_START = ["initial_budget", "starting_bid", "premium_price", "premium_threshold", "premium_per_team",
                      "premium_enabled"]


class SettingsForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = AuctionSettings
        exclude = ["event"]

    def __init__(self, *a, locked=False, **kw):
        super().__init__(*a, **kw)
        if locked:
            for name in LOCKED_AFTER_START:
                self.fields[name].disabled = True
                self.fields[name].help_text = "Locked once the auction has started."
        self._style()


class TeamForm(StyledMixin, forms.ModelForm):
    logo_upload = forms.FileField(required=False, label="Team logo", validators=[validate_image_upload])
    remove_logo = forms.BooleanField(required=False)

    class Meta:
        model = Team
        fields = ["name", "short_name", "color", "color_name", "member_capacity", "sort_order"]
        widgets = {"color": forms.TextInput(attrs={"type": "color"})}

    def __init__(self, *a, locked=False, **kw):
        super().__init__(*a, **kw)
        if locked:
            self.fields["member_capacity"].disabled = True
            self.fields["member_capacity"].help_text = "Locked once the auction has started."
        self._style()
        self.fields["color"].widget.attrs["class"] = "form-control form-control-color w-100"

    def clean_color(self):
        return self.cleaned_data["color"].upper()


class CaptainForm(StyledMixin, forms.Form):
    name = forms.CharField(max_length=120, label="Captain name")
    username = forms.SlugField(max_length=150, label="Login username")
    password = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False),
                               help_text="Leave blank to keep the current password.")
    photo_upload = forms.FileField(required=False, label="Captain photo", validators=[validate_image_upload])

    def __init__(self, *a, existing=None, **kw):
        self.existing = existing
        super().__init__(*a, **kw)
        self._style()

    def clean(self):
        data = super().clean()
        username, password = data.get("username"), data.get("password")
        User = get_user_model()
        user = User.objects.filter(username=username).first() if username else None
        needs_password = user is None
        if needs_password and not password:
            self.add_error("password", "A password is required for a new captain login.")
        if password:
            try:
                validate_password(password, user)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        if user and (user.is_superuser or getattr(getattr(user, "profile", None), "role", "") == "admin"):
            self.add_error("username", "Administrator accounts cannot be captains.")
        return data


class CapacityForm(forms.Form):
    smaller_team = forms.IntegerField(required=False)


class MemberForm(StyledMixin, forms.ModelForm):
    photo_upload = forms.FileField(required=False, label="Profile photo", validators=[validate_image_upload])
    remove_photo = forms.BooleanField(required=False)

    class Meta:
        model = Member
        fields = ["member_code", "full_name", "member_number", "category", "skill", "description", "base_price",
                  "photo_filename"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *a, event=None, **kw):
        self.event = event
        super().__init__(*a, **kw)
        self._style()

    def clean_member_code(self):
        code = self.cleaned_data["member_code"].strip()
        qs = Member.objects.filter(event=self.event, member_code__iexact=code)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("A member with this ID already exists in this auction.")
        return code


class ExcelImportForm(StyledMixin, forms.Form):
    excel = forms.FileField(label="Members Excel file (.xlsx)")
    photos_zip = forms.FileField(required=False, label="Photos ZIP (optional)")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()
        self.fields["excel"].widget.attrs["accept"] = ".xlsx,.xlsm"
        self.fields["photos_zip"].widget.attrs["accept"] = ".zip"


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *a, **kw):
        kw.setdefault("widget", MultipleFileInput(attrs={"multiple": True, "accept": "image/*"}))
        super().__init__(*a, **kw)

    def clean(self, data, initial=None):
        single = super().clean
        if isinstance(data, (list, tuple)):
            return [single(d, initial) for d in data]
        return [single(data, initial)] if data else []


class PhotoUploadForm(StyledMixin, forms.Form):
    photos = MultipleFileField(required=False, label="Image files")
    photos_zip = forms.FileField(required=False, label="…or a ZIP of photos")
    overwrite = forms.BooleanField(required=False, initial=True, label="Replace existing photos")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()
        self.fields["photos_zip"].widget.attrs["accept"] = ".zip"

    def clean(self):
        data = super().clean()
        if not data.get("photos") and not data.get("photos_zip"):
            raise forms.ValidationError("Choose image files or a ZIP archive.")
        return data

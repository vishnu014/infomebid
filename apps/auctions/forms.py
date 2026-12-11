from django import forms
from django.conf import settings

from apps.members.services.images import ALLOWED_EXTENSIONS

from .models import AuctionEvent, Member, Team


def validate_image(f):
    if not f:
        return f
    if f.size > settings.MAX_PHOTO_UPLOAD_MB * 1024 * 1024:
        raise forms.ValidationError(f"Image must be smaller than {settings.MAX_PHOTO_UPLOAD_MB} MB.")
    if not any(f.name.lower().endswith(ext) for ext in ALLOWED_EXTENSIONS):
        raise forms.ValidationError("Allowed formats: JPG, PNG, WEBP, GIF, BMP.")
    return f


class MemberForm(forms.ModelForm):
    photo_upload = forms.FileField(required=False, validators=[validate_image])
    remove_photo = forms.BooleanField(required=False)

    class Meta:
        model = Member
        fields = ["member_code", "full_name", "member_number", "category", "skill", "description"]

    def __init__(self, *a, event=None, **kw):
        self.event = event
        super().__init__(*a, **kw)

    def clean_member_code(self):
        code = self.cleaned_data["member_code"].strip()
        qs = Member.objects.filter(event=self.event, member_code__iexact=code)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("Another member already has this ID.")
        return code


class TeamForm(forms.ModelForm):
    logo_upload = forms.FileField(required=False, validators=[validate_image])
    captain_photo_upload = forms.FileField(required=False, validators=[validate_image])

    class Meta:
        model = Team
        fields = ["name", "short_name", "color", "captain_name", "capacity"]

    def clean_color(self):
        return self.cleaned_data["color"].upper()

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if Team.objects.filter(event=self.instance.event, name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another team already has this name.")
        return name


class SettingsForm(forms.ModelForm):
    class Meta:
        model = AuctionEvent
        fields = ["name", "initial_budget", "min_price", "premium_threshold", "reserve_for_slots"]

    def clean(self):
        data = super().clean()
        if data.get("premium_threshold") and data.get("min_price") and data["premium_threshold"] <= data["min_price"]:
            self.add_error("premium_threshold", "Premium threshold must be higher than the minimum price.")
        return data


class CreateEventForm(forms.Form):
    name = forms.CharField(max_length=150)
    team_count = forms.IntegerField(min_value=2, max_value=6, initial=3)
    expected_members = forms.IntegerField(min_value=1, max_value=2000, initial=47)
    initial_budget = forms.IntegerField(min_value=1, initial=200)
    premium_threshold = forms.IntegerField(min_value=2, initial=15)


def errors_text(form):
    parts = []
    for field, errs in form.errors.items():
        label = form.fields[field].label if field in form.fields and form.fields[field].label else field
        label = "" if field == "__all__" else f"{str(label).replace('_', ' ').capitalize()}: "
        parts.append(label + " ".join(errs))
    return " ".join(parts)

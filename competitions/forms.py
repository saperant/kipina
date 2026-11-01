from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from .models import AccessCode, Competition, Role, Task

User = get_user_model()


class CompetitionForm(forms.ModelForm):
    class Meta:
        model = Competition
        fields = ["name", "slug", "results_public"]
        help_texts = {"slug": _("Used in web addresses. Letters, numbers, hyphens.")}


class AddMemberForm(forms.Form):
    """Add an existing user by username/email, or invite a new one by email."""

    identifier = forms.CharField(
        label=_("Username or email address"),
        max_length=254,
    )
    role = forms.ChoiceField(label=_("Role"))

    def __init__(self, *args, roles, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = [(r.value, r.label) for r in roles]
        if Role.JUDGE in roles:
            self.fields["role"].initial = Role.JUDGE

    def clean_identifier(self):
        identifier = self.cleaned_data["identifier"].strip()
        user = User.objects.filter(username=identifier).first()
        if user is None and "@" in identifier:
            user = User.objects.filter(email__iexact=identifier).first()
            if user is None:
                forms.EmailField().clean(identifier)  # validate email syntax
        if user is None and "@" not in identifier:
            raise forms.ValidationError(
                _("No user with this username. Enter an email address to send an invitation.")
            )
        self.cleaned_data["user"] = user
        return identifier


class ChangeRoleForm(forms.Form):
    role = forms.ChoiceField(label=_("Role"))

    def __init__(self, *args, roles, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = [(r.value, r.label) for r in roles]


class TaskChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, task):
        return f"{task.series.name}: {task.number}. {task.name}"


class AccessCodeForm(forms.ModelForm):
    class Meta:
        model = AccessCode
        fields = ["label", "role", "tasks", "expires_at"]
        widgets = {"expires_at": forms.DateTimeInput(attrs={"type": "datetime-local"})}
        help_texts = {"expires_at": _("Leave empty for no expiry. You can always revoke a code.")}
        field_classes = {"tasks": TaskChoiceField}

    def __init__(self, *args, competition, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tasks"].queryset = (
            Task.objects.filter(series__competition=competition)
            .select_related("series")
            .order_by("series__position", "series__pk", "number", "pk")
        )
        self.fields["tasks"].widget = forms.CheckboxSelectMultiple(
            choices=self.fields["tasks"].choices
        )
        self.fields["tasks"].required = False


class RedeemCodeForm(forms.Form):
    code = forms.CharField(label=_("Access code"), max_length=40)

    def clean_code(self):
        code = AccessCode.find_usable(self.cleaned_data["code"])
        if code is None:
            raise forms.ValidationError(_("This code is not valid or has expired."))
        self.cleaned_data["access_code"] = code
        return self.cleaned_data["code"]


class ImportForm(forms.Form):
    file = forms.FileField(
        label=_("Kipa backup file"),
        help_text=_("The XML file saved from old Kipa (Tallenna kisa)."),
    )
    name = forms.CharField(
        label=_("Name"),
        max_length=200,
        required=False,
        help_text=_("Leave empty to use the file name."),
    )
    slug = forms.SlugField(
        label=_("Short name"),
        max_length=60,
        required=False,
        help_text=_("Used in web addresses. Leave empty to make one from the name."),
    )
    results_public = forms.BooleanField(label=_("Results are public"), required=False)

    def clean(self):
        cleaned = super().clean()
        from django.utils.text import slugify

        upload = cleaned.get("file")
        name = cleaned.get("name") or (
            upload.name.split(".")[0].replace("_", " ") if upload else ""
        )
        slug = cleaned.get("slug") or slugify(name)
        if not slug:
            self.add_error("slug", _("Give a short name."))
        elif Competition.objects.filter(slug=slug).exists():
            self.add_error("slug", _("A competition with this short name already exists."))
        if upload and upload.size > 50 * 1024 * 1024:
            self.add_error("file", _("The file is too large."))
        return cleaned

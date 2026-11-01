from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from .models import AccessCode, Competition, Role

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


class AccessCodeForm(forms.ModelForm):
    class Meta:
        model = AccessCode
        fields = ["label", "role", "expires_at"]
        widgets = {"expires_at": forms.DateTimeInput(attrs={"type": "datetime-local"})}
        help_texts = {"expires_at": _("Leave empty for no expiry. You can always revoke a code.")}


class RedeemCodeForm(forms.Form):
    code = forms.CharField(label=_("Access code"), max_length=40)

    def clean_code(self):
        code = AccessCode.find_usable(self.cleaned_data["code"])
        if code is None:
            raise forms.ValidationError(_("This code is not valid or has expired."))
        self.cleaned_data["access_code"] = code
        return self.cleaned_data["code"]

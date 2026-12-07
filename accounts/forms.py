from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.utils.translation import gettext_lazy as _

User = get_user_model()


def validate_unique_email(email, exclude_pk=None):
    if not email:
        return
    qs = User.objects.filter(email__iexact=email)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists():
        raise forms.ValidationError(_("A user with this email address already exists."))


def validate_username(username):
    """Usernames can't contain "@": one that looks like someone's email address
    could take their place when members are added or people log in by email."""
    if "@" in (username or ""):
        raise forms.ValidationError(_("A username can't contain @."))


class _UsernameMixin:
    def clean_username(self):
        username = super().clean_username()
        validate_username(username)
        return username


class SignupForm(_UsernameMixin, UserCreationForm):
    """Self sign-up (open mode). Email is optional."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["username", "first_name", "last_name", "email"]

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip()
        validate_unique_email(email)
        return email


class InvitationSignupForm(_UsernameMixin, UserCreationForm):
    """Sign-up through an invitation. The email comes from the invitation."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["username", "first_name", "last_name"]

    def __init__(self, *args, email, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.email = email

    def clean(self):
        cleaned = super().clean()
        validate_unique_email(self.instance.email)
        return cleaned


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "email"]

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip()
        validate_unique_email(email, exclude_pk=self.instance.pk)
        return email


class SiteInvitationForm(forms.Form):
    email = forms.EmailField(label=_("Email address"))
    can_create_competitions = forms.BooleanField(
        label=_("May create competitions"), required=False, initial=True
    )

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        validate_unique_email(email)
        return email

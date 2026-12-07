from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class UsernameOrEmailBackend(ModelBackend):
    """Log in with either the username or the email address.

    Usernames are matched exactly (as Django does), emails case-insensitively.
    Input with "@" is tried as an email address first.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        if username is None:
            username = kwargs.get(User.USERNAME_FIELD)
        if username is None or password is None:
            return None
        user = None
        if "@" in username:  # an email address first: older usernames may contain "@"
            user = User._default_manager.filter(email__iexact=username).first()
        if user is None:
            user = User._default_manager.filter(username=username).first()
        if user is None:
            # Run the hasher anyway so timing doesn't reveal unknown users.
            User().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None

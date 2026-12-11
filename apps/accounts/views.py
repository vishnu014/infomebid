from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect

from .ratelimit import client_ip, hit


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        if not hit(f"login:{client_ip(request)}", limit=10, window_seconds=60):
            messages.error(request, "Too many login attempts. Please wait a minute and try again.")
            return redirect("accounts:login")
        return super().post(request, *args, **kwargs)


class LogoutView(auth_views.LogoutView):
    pass

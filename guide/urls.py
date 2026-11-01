from django.urls import path

from . import views

app_name = "guide"

urlpatterns = [
    path("", views.topic, name="index"),
    path("<slug:topic>/", views.topic, name="topic"),
]

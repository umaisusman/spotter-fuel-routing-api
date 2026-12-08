from django.urls import include, path

from api.views import DemoView

urlpatterns = [
    path("", DemoView.as_view(), name="demo"),
    path("api/", include("api.urls")),
]

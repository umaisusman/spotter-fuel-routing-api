from django.apps import AppConfig


class ApiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "api"

    def ready(self):
        # Preload the station index at startup so the first request is fast.
        # Guarded: management commands that do not need it should not crash
        # if the generated file is missing.
        try:
            from api.services.stations import get_station_index

            get_station_index()
        except Exception:
            pass

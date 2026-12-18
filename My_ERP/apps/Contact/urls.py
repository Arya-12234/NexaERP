from django.urls import path

from apps.Contact.views import ContactSubmissionView

urlpatterns = [
    path("", ContactSubmissionView.as_view(), name="contact-submission"),
]

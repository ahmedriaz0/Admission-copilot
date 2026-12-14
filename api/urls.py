from django.urls import path

from . import views as v

urlpatterns = [
    path("config", v.config),
    path("consent", v.consent),
    path("auth/verify-cnic", v.verify_cnic),
    path("auth/verify-otp", v.verify_otp),
    path("auth/resend-otp", v.resend_otp),
    path("results/fetch", v.fetch_results),
    path("results/manual", v.manual_result),
    path("results/confirm", v.confirm_results),
    path("results/<int:pk>/card", v.result_card),
    path("me", v.me),
    path("profile/interests", v.set_interests),
    path("universities", v.universities),
    path("entry-tests", v.set_entry_tests),
    path("programs/explore", v.explore),
    path("programs/chances", v.chances),
    path("recommendations", v.recommendations),
    path("guidance/alternates", v.alternates),
    path("shortlist", v.set_shortlist),
    path("applications", v.create_application),
    path("applications/list", v.applications_list),
    path("applications/<int:pk>", v.application),
    path("applications/<int:pk>/approve", v.approve_application),
    path("applications/<int:pk>/withdraw", v.withdraw_application),
    path("applications/<int:pk>/datapack", v.datapack),
    path("chatbot/query", v.chatbot),
    path("report", v.report),
    path("user/delete-account", v.delete_account),
]

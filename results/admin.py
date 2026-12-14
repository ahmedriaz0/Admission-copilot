from django.contrib import admin, messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.html import format_html

from . import review, storage
from .models import ResultCard, ReviewItem


class StateFilter(admin.SimpleListFilter):
    """The queue shows pending items by default."""

    title = "state"
    parameter_name = "state"

    def lookups(self, request, model_admin):
        return [("pending", "Pending"), ("done", "Decided"), ("all", "All")]

    def queryset(self, request, qs):
        v = self.value() or "pending"
        return qs.filter(resolved_at__isnull=(v == "pending")) if v != "all" else qs

    def choices(self, changelist):
        for v, label in self.lookup_choices:
            yield {"selected": (self.value() or "pending") == v, "query_string": changelist.get_query_string({self.parameter_name: v}), "display": label}


@admin.register(ReviewItem)
class ReviewItemAdmin(admin.ModelAdmin):
    """Reviewer queue: pending items with the student, the entered result, the uploaded card and the gazette name-match together."""

    list_display = ("id", "reason", "student", "result", "result_status", "card", "name_match", "created_at", "decision", "decide_link")
    list_filter = (StateFilter, "reason")
    list_select_related = ("profile", "board_result")
    ordering = ("created_at",)
    readonly_fields = ("profile", "board_result", "reason", "detail", "decision", "note", "resolved_by", "resolved_at", "created_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Student")
    def student(self, o):
        return f"{o.profile.full_name} (s/o {o.profile.father_name}){'' if o.profile.identity_verified_at else ' - identity unverified'}"

    @admin.display(description="Result")
    def result(self, o):
        r = o.board_result
        return f"{r.level}: {r.marks_obtained}/{r.marks_total}, {r.board}, roll {r.roll_number}, {r.year}" if r else o.detail

    @admin.display(description="Result status")
    def result_status(self, o):
        return o.board_result.status if o.board_result else "-"

    @admin.display(description="Card")
    def card(self, o):
        c = getattr(o.board_result, "card", None) if o.board_result else None
        return format_html('<a href="{}">download</a>', reverse("admin:results_resultcard_download", args=[c.pk])) if c else "none"

    @admin.display(description="Name match / gazette")
    def name_match(self, o):
        return review.status_line(o)

    @admin.display(description="")
    def decide_link(self, o):
        return "" if o.resolved_at else format_html('<a href="{}">Review</a>', reverse("admin:results_reviewitem_decide", args=[o.pk]))

    def get_urls(self):
        return [path("<int:pk>/decide/", self.admin_site.admin_view(self.decide_view), name="results_reviewitem_decide")] + super().get_urls()

    def decide_view(self, request, pk):
        item = ReviewItem.objects.select_related("profile", "board_result").filter(pk=pk).first()
        if not item:
            raise Http404
        if not self.has_change_permission(request, item):
            raise Http404
        error = None
        if request.method == "POST":
            try:
                review.decide(item, request.user, request.POST.get("decision", ""), request.POST.get("note", ""))
                messages.success(request, f"Decision '{request.POST['decision']}' recorded.")
                return redirect(reverse("admin:results_reviewitem_changelist"))
            except ValueError as e:
                error = str(e)
        text, _ = review.gazette_comparison(item)
        card = getattr(item.board_result, "card", None) if item.board_result else None
        return render(request, "admin/results/decide.html", {
            **self.admin_site.each_context(request), "title": f"Review item {item.pk}", "item": item, "result": item.board_result,
            "card": card, "comparison": text, "error": error, "opts": self.model._meta})


@admin.register(ResultCard)
class ResultCardAdmin(admin.ModelAdmin):
    """Reviewers can download a card to check a self-reported result. Cards cannot be added or edited here."""

    list_display = ("id", "board_result", "content_type", "size", "created_at")
    readonly_fields = ("board_result", "profile", "storage_name", "content_type", "size", "sha256", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def get_urls(self):
        return [path("<int:pk>/download/", self.admin_site.admin_view(self.download), name="results_resultcard_download")] + super().get_urls()

    def download(self, request, pk):
        card = ResultCard.objects.filter(pk=pk).first()
        if not card or not self.has_view_permission(request, card):
            raise Http404
        resp = HttpResponse(storage.load(card.storage_name), content_type=card.content_type)
        resp["Content-Disposition"] = f'attachment; filename="result-card-{card.pk}"'
        resp["X-Content-Type-Options"] = "nosniff"
        resp["Cache-Control"] = "private, no-store"
        return resp

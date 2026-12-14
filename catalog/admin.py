from pathlib import Path

from django import forms
from django.contrib import admin, messages
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.urls import path, reverse

from .importer import COLUMNS, ORDER, import_files
from .models import Merit, Program, University

TEMPLATES = Path(__file__).resolve().parent / "csv_templates"


class ImportForm(forms.Form):
    kind = forms.ChoiceField(choices=[(k, f"{k}.csv") for k in ORDER], label="File type")
    file = forms.FileField(label="CSV file")
    dry_run = forms.BooleanField(required=False, initial=True, label="Check only (write nothing)")
    skip_bad = forms.BooleanField(required=False, label="Import the good rows even if some rows are bad")


class ProgramInline(admin.TabularInline):
    model = Program
    extra = 0
    fields = ("name", "field", "accreditation_status", "accreditation_body", "last_verified_date")
    show_change_link = True


class MeritInline(admin.TabularInline):
    model = Merit
    extra = 0


@admin.register(University)
class UniversityAdmin(admin.ModelAdmin):
    list_display = ("name", "city", "sector", "hec_recognised", "last_verified_date", "is_demo")
    list_filter = ("sector", "hec_recognised", "is_demo", "city")
    search_fields = ("name", "city", "aliases")
    inlines = [ProgramInline]
    change_list_template = "admin/catalog/university/change_list.html"

    def get_urls(self):
        return [
            path("import-csv/", self.admin_site.admin_view(self.import_view), name="catalog_import_csv"),
            path("import-csv/template/<str:kind>/", self.admin_site.admin_view(self.template_view), name="catalog_csv_template"),
        ] + super().get_urls()

    def template_view(self, request, kind):
        if kind not in COLUMNS:
            raise Http404
        return FileResponse(open(TEMPLATES / f"{kind}.csv", "rb"), as_attachment=True, filename=f"{kind}.csv")

    def import_view(self, request):
        if not self.has_add_permission(request):
            messages.error(request, "You need permission to add universities to import data.")
            return redirect(reverse("admin:catalog_university_changelist"))
        reports, form = None, ImportForm(request.POST or None, request.FILES or None)
        if request.method == "POST" and form.is_valid():
            text = form.cleaned_data["file"].read().decode("utf-8-sig", errors="replace")
            reports = import_files({form.cleaned_data["kind"]: text}, dry_run=form.cleaned_data["dry_run"],
                                   skip_bad=form.cleaned_data["skip_bad"])
        return render(request, "admin/catalog/import_csv.html", {
            **self.admin_site.each_context(request), "title": "Import catalog data from CSV", "form": form, "reports": reports,
            "columns": COLUMNS, "opts": self.model._meta})


@admin.register(Program)
class ProgramAdmin(admin.ModelAdmin):
    list_display = ("name", "university", "field", "accreditation_status", "accreditation_body", "last_verified_date")
    list_filter = ("field", "accreditation_status", "accreditation_body", "university__is_demo")
    search_fields = ("name", "university__name")
    inlines = [MeritInline]


@admin.register(Merit)
class MeritAdmin(admin.ModelAdmin):
    list_display = ("program", "year", "category", "closing_merit", "last_verified_date")
    list_filter = ("year", "category")
    search_fields = ("program__name", "program__university__name")

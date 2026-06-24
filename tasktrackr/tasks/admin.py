from django.contrib import admin
from .models import Task

@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'priority', 'due_date', 'is_completed', 'created_at')
    list_filter = ('is_completed', 'category', 'priority')
    search_fields = ('title', 'description')
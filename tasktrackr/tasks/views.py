import calendar
import json
from collections import defaultdict
from datetime import date

from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .ai_helper import chat_navigate
from .forms import TaskForm
from .models import Task
from .task_actions import execute_task_actions


def _task_summary():
    """Build a lightweight task list for AI context."""
    tasks = Task.objects.all().order_by('is_completed', 'due_date', '-created_at')[:30]
    return [
        {
            "id": t.pk,
            "title": t.title,
            "category": t.category,
            "priority": t.priority,
            "priority_label": t.get_priority_display(),
            "due_date": t.due_date.isoformat() if t.due_date else None,
            "is_completed": t.is_completed,
        }
        for t in tasks
    ]


def task_list(request):
    status_filter = request.GET.get('status', 'all')

    qs = Task.objects.all().order_by('is_completed', 'due_date', '-created_at')
    if status_filter == 'active':
        qs = qs.filter(is_completed=False)
    elif status_filter == 'completed':
        qs = qs.filter(is_completed=True)

    total = Task.objects.count()
    completed = Task.objects.filter(is_completed=True).count()
    active = total - completed

    by_category = (
        Task.objects.values('category')
        .annotate(count=Count('id'))
        .order_by('-count')
    )

    overdue = Task.objects.filter(
        is_completed=False,
        due_date__lt=date.today(),
    ).count()

    context = {
        'tasks': qs,
        'total': total,
        'completed': completed,
        'active': active,
        'overdue': overdue,
        'by_category': by_category,
        'status_filter': status_filter,
    }
    return render(request, 'tasks/task_list.html', context)


def task_create(request):
    if request.method == 'POST':
        form = TaskForm(request.POST)
        if form.is_valid():
            form.save()
            if request.POST.get('return_to') == 'calendar':
                year = request.POST.get('calendar_year')
                month = request.POST.get('calendar_month')
                if year and month:
                    return redirect(reverse('task_calendar') + f'?year={year}&month={month}')
                return redirect('task_calendar')
            return redirect('task_list')
    else:
        initial = {}
        due_date_str = request.GET.get('due_date')
        if due_date_str:
            try:
                initial['due_date'] = date.fromisoformat(due_date_str)
            except ValueError:
                pass
        form = TaskForm(initial=initial)

    return_to = request.GET.get('return_to', '')
    calendar_year = request.GET.get('year', '')
    calendar_month = request.GET.get('month', '')

    cancel_href = reverse('task_list')
    if return_to == 'calendar':
        if calendar_year and calendar_month:
            cancel_href = reverse('task_calendar') + f'?year={calendar_year}&month={calendar_month}'
        else:
            cancel_href = reverse('task_calendar')

    context = {
        'form': form,
        'title': 'Create Task',
        'cancel_href': cancel_href,
        'return_to': return_to,
        'calendar_year': calendar_year,
        'calendar_month': calendar_month,
        'prefilled_date': request.GET.get('due_date', ''),
    }
    return render(request, 'tasks/task_form.html', context)


def task_edit(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if request.method == 'POST':
        form = TaskForm(request.POST, instance=task)
        if form.is_valid():
            form.save()
            return redirect('task_list')
    else:
        form = TaskForm(instance=task)
    return render(request, 'tasks/task_form.html', {
        'form': form,
        'title': 'Edit Task',
        'cancel_href': reverse('task_list'),
    })


def task_delete(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if request.method == 'POST':
        task.delete()
        return redirect('task_list')
    return render(request, 'tasks/task_confirm_delete.html', {'task': task})


def task_toggle_complete(request, pk):
    task = get_object_or_404(Task, pk=pk)
    task.is_completed = not task.is_completed
    task.save()
    return redirect(request.META.get('HTTP_REFERER', 'task_list'))


def task_calendar(request):
    today = date.today()
    try:
        year = int(request.GET.get('year', today.year))
        month = int(request.GET.get('month', today.month))
    except (TypeError, ValueError):
        year, month = today.year, today.month

    month = max(1, min(12, month))

    tasks = Task.objects.filter(
        due_date__year=year,
        due_date__month=month,
    ).order_by('due_date', '-priority')

    tasks_by_date = defaultdict(list)
    for task in tasks:
        tasks_by_date[task.due_date.day].append(task)

    unscheduled = Task.objects.filter(
        due_date__isnull=True,
        is_completed=False,
    ).order_by('-priority', '-created_at')

    if month == 1:
        prev_year, prev_month = year - 1, 12
    else:
        prev_year, prev_month = year, month - 1

    if month == 12:
        next_year, next_month = year + 1, 1
    else:
        next_year, next_month = year, month + 1

    cal = calendar.Calendar(firstweekday=6)
    month_days = cal.monthdayscalendar(year, month)

    weeks = []
    for week in month_days:
        week_data = []
        for day in week:
            if day == 0:
                week_data.append({'day': 0, 'tasks': [], 'is_today': False, 'is_past': False})
            else:
                cell_date = date(year, month, day)
                week_data.append({
                    'day': day,
                    'date_iso': cell_date.isoformat(),
                    'tasks': tasks_by_date.get(day, []),
                    'is_today': cell_date == today,
                    'is_past': cell_date < today,
                })
        weeks.append(week_data)

    context = {
        'year': year,
        'month': month,
        'month_name': calendar.month_name[month],
        'weeks': weeks,
        'unscheduled': unscheduled,
        'today': today,
        'prev_year': prev_year,
        'prev_month': prev_month,
        'next_year': next_year,
        'next_month': next_month,
        'task_count': tasks.count(),
    }
    return render(request, 'tasks/calendar.html', context)


def chat(request):
    """AI navigation assistant page."""
    if 'chat_history' not in request.session:
        request.session['chat_history'] = []

    context = {
        'chat_history': request.session.get('chat_history', []),
        'suggested_prompts': [
            "Create a task called Buy groceries",
            "What tasks are overdue?",
            "Mark my oldest task as done",
            "Take me to the calendar",
        ],
    }
    return render(request, 'tasks/chat.html', context)


@require_POST
def chat_api(request):
    """JSON endpoint for AI navigation chat."""
    try:
        body = json.loads(request.body)
        user_message = body.get('message', '').strip()
    except json.JSONDecodeError:
        user_message = request.POST.get('message', '').strip()

    if not user_message:
        return JsonResponse({"ok": False, "error": "Message is required."}, status=400)

    history = request.session.get('chat_history', [])
    result = chat_navigate(user_message, _task_summary(), history)

    task_results = execute_task_actions(result.get('task_actions', []))
    if task_results and any(r.get('ok') for r in task_results):
        result.setdefault('links', [])
        if not any(link.get('url') == '/' for link in result['links']):
            result['links'].insert(0, {"label": "View Tasks", "url": "/"})

    history.append({
        "user": user_message,
        "assistant": result.get("message", ""),
        "links": result.get("links", []),
        "task_results": task_results,
    })
    request.session['chat_history'] = history[-20:]
    request.session.modified = True

    return JsonResponse({
        "ok": True,
        "message": result.get("message", ""),
        "links": result.get("links", []),
        "redirect_url": result.get("redirect_url"),
        "task_results": task_results,
    })


@require_POST
def chat_clear(request):
    """Clear chat history."""
    request.session['chat_history'] = []
    return JsonResponse({"ok": True})

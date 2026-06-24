from datetime import date

from django.core.exceptions import ValidationError

from .models import Task

PRIORITY_LABELS = {1: 'Low', 2: 'Medium', 3: 'High'}
PRIORITY_ALIASES = {
    'low': 1,
    'medium': 2,
    'med': 2,
    'high': 3,
    'urgent': 3,
}


def _parse_due_date(value):
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValidationError(f'Invalid due date: {value}') from exc


def _parse_priority(value):
    if value is None or value == '':
        return 2
    if isinstance(value, int):
        if value in PRIORITY_LABELS:
            return value
        raise ValidationError(f'Invalid priority: {value}')
    text = str(value).strip().lower()
    if text.isdigit():
        num = int(text)
        if num in PRIORITY_LABELS:
            return num
        raise ValidationError(f'Invalid priority: {value}')
    if text in PRIORITY_ALIASES:
        return PRIORITY_ALIASES[text]
    raise ValidationError(f'Invalid priority: {value}')


def _task_snapshot(task: Task) -> dict:
    return {
        'id': task.pk,
        'title': task.title,
        'category': task.category,
        'priority': task.priority,
        'priority_label': task.get_priority_display(),
        'due_date': task.due_date.isoformat() if task.due_date else None,
        'is_completed': task.is_completed,
    }


def execute_task_action(action: dict) -> dict:
    """Execute one structured task action against the database."""
    action_type = (action.get('action') or action.get('type') or '').strip().lower()
    if not action_type:
        return {'ok': False, 'action': 'unknown', 'error': 'Missing action type.'}

    try:
        if action_type == 'create':
            title = (action.get('title') or '').strip()
            if not title:
                return {'ok': False, 'action': 'create', 'error': 'Title is required.'}

            task = Task.objects.create(
                title=title,
                description=(action.get('description') or '').strip(),
                category=(action.get('category') or '').strip(),
                priority=_parse_priority(action.get('priority', 2)),
                due_date=_parse_due_date(action.get('due_date')),
                is_completed=bool(action.get('is_completed', False)),
            )
            return {
                'ok': True,
                'action': 'create',
                'message': f'Created task "{task.title}".',
                'task': _task_snapshot(task),
            }

        if action_type == 'update':
            task_id = action.get('id') or action.get('task_id')
            if not task_id:
                return {'ok': False, 'action': 'update', 'error': 'Task id is required.'}

            task = Task.objects.get(pk=task_id)
            changed = []

            if 'title' in action:
                title = (action.get('title') or '').strip()
                if not title:
                    return {'ok': False, 'action': 'update', 'error': 'Title cannot be empty.'}
                task.title = title
                changed.append('title')

            if 'description' in action:
                task.description = (action.get('description') or '').strip()
                changed.append('description')

            if 'category' in action:
                task.category = (action.get('category') or '').strip()
                changed.append('category')

            if 'priority' in action:
                task.priority = _parse_priority(action.get('priority'))
                changed.append('priority')

            if 'due_date' in action:
                task.due_date = _parse_due_date(action.get('due_date'))
                changed.append('due date')

            if 'is_completed' in action:
                task.is_completed = bool(action.get('is_completed'))
                changed.append('status')

            if not changed:
                return {
                    'ok': False,
                    'action': 'update',
                    'error': 'No fields provided to update.',
                }

            task.save()
            return {
                'ok': True,
                'action': 'update',
                'message': f'Updated "{task.title}" ({", ".join(changed)}).',
                'task': _task_snapshot(task),
            }

        if action_type == 'delete':
            task_id = action.get('id') or action.get('task_id')
            if not task_id:
                return {'ok': False, 'action': 'delete', 'error': 'Task id is required.'}

            task = Task.objects.get(pk=task_id)
            title = task.title
            task.delete()
            return {
                'ok': True,
                'action': 'delete',
                'message': f'Deleted task "{title}".',
                'task_id': task_id,
            }

        return {'ok': False, 'action': action_type, 'error': f'Unknown action: {action_type}.'}

    except Task.DoesNotExist:
        return {'ok': False, 'action': action_type, 'error': 'Task not found.'}
    except ValidationError as exc:
        return {'ok': False, 'action': action_type, 'error': str(exc)}


def execute_task_actions(actions: list[dict]) -> list[dict]:
    if not actions:
        return []
    return [execute_task_action(action) for action in actions]

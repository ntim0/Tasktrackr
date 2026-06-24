import json
import os
import re
from datetime import date, timedelta

from openai import OpenAI

_client = None


def _get_client():
    global _client
    if _client is None:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return None
        _client = OpenAI(api_key=api_key)
    return _client

NAV_ROUTES = """
Available pages in TaskTrackr:
- / (Tasks) — View all tasks. Filters: ?status=all, ?status=active, ?status=completed
- /create/ — Create a new task
- /calendar/ — Calendar view showing tasks by due date
- /edit/<id>/ — Edit a specific task (use task id from context)
- /chat/ — AI assistant page
"""

SYSTEM_PROMPT = f"""You are TaskTrackr's AI assistant. Help users manage tasks, perform CRUD operations, and navigate the app.

{NAV_ROUTES}

You have access to the user's current tasks (provided in context). You can:
- Answer questions about their tasks (overdue, high priority, by category, etc.)
- Create, update, and delete tasks directly in the backend when the user asks
- Suggest where to go in the app
- Provide navigation links

Always respond with valid JSON in this exact format:
{{
  "message": "Your helpful reply to the user",
  "links": [
    {{"label": "Button text", "url": "/path/"}}
  ],
  "redirect_url": null,
  "task_actions": []
}}

Rules:
- "links" should contain 0-3 relevant navigation buttons. Use real paths from the routes above.
- Set "redirect_url" to a path ONLY when the user explicitly asks to go somewhere (e.g. "take me to calendar"). Otherwise null.
- For task-specific links use /edit/<id>/ with the actual task id from context.
- Use "task_actions" to create, update, or delete tasks when the user asks. Supported actions:
  - create: {{"action": "create", "title": "...", "description": "...", "category": "...", "priority": 1|2|3, "due_date": "YYYY-MM-DD" or null, "is_completed": false}}
  - update: {{"action": "update", "id": 123, "title": "...", "description": "...", "category": "...", "priority": 1|2|3, "due_date": "YYYY-MM-DD" or null, "is_completed": true|false}}
  - delete: {{"action": "delete", "id": 123}}
- When the user asks to add/create a task, include a create action with the parsed details instead of only linking to /create/.
- When the user asks to edit/update/complete/rename a task, include an update action with the task id from context.
- When the user asks to delete/remove a task, include a delete action with the task id from context.
- Only include fields that should change on update. Match tasks by id or by closest title match from context.
- Be concise and friendly. Keep "message" under 3 sentences unless listing tasks.
- If asked about tasks not in context, say you only see their current task list.
"""


def _build_task_context(tasks: list[dict]) -> str:
    if not tasks:
        return "The user has no tasks yet."
    lines = ["Current tasks:"]
    today = date.today()
    for t in tasks:
        due = t.get("due_date") or "no due date"
        status = "completed" if t.get("is_completed") else "active"
        overdue = ""
        if t.get("due_date") and not t.get("is_completed"):
            due_date = date.fromisoformat(t["due_date"]) if isinstance(t["due_date"], str) else t["due_date"]
            if due_date < today:
                overdue = " [OVERDUE]"
        lines.append(
            f'  - id={t["id"]} "{t["title"]}" | {status} | priority={t.get("priority_label", "?")} '
            f'| due={due}{overdue} | category={t.get("category") or "none"}'
        )
    return "\n".join(lines)


def _parse_ai_response(raw: str) -> dict:
    """Extract JSON from AI response, handling markdown fences."""
    text = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence_match:
        text = fence_match.group(1).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "message" in data:
            data.setdefault("links", [])
            data.setdefault("redirect_url", None)
            data.setdefault("task_actions", [])
            if not isinstance(data.get("task_actions"), list):
                data["task_actions"] = []
            return data
    except json.JSONDecodeError:
        pass
    return {"message": raw, "links": [], "redirect_url": None, "task_actions": []}


def _find_task_by_reference(tasks: list[dict], reference: str) -> dict | None:
    ref = reference.strip().lower()
    if not ref:
        return None

    for task in tasks:
        if str(task.get("id")) == ref:
            return task

    exact = [t for t in tasks if t.get("title", "").lower() == ref]
    if len(exact) == 1:
        return exact[0]

    partial = [t for t in tasks if ref in t.get("title", "").lower()]
    if len(partial) == 1:
        return partial[0]

    return None


def _extract_quoted_text(message: str) -> str | None:
    quoted = re.search(r'"([^"]+)"', message)
    if quoted:
        return quoted.group(1).strip()
    quoted = re.search(r"'([^']+)'", message)
    if quoted:
        return quoted.group(1).strip()
    return None


def _extract_task_title(message: str) -> str | None:
    quoted = _extract_quoted_text(message)
    if quoted:
        return quoted

    patterns = [
        r'(?:create|add|new)\s+(?:a\s+)?task(?:\s+(?:called|named|titled))?\s+(.+)$',
        r'(?:delete|remove)\s+(?:the\s+)?task(?:\s+(?:called|named|titled))?\s+(.+)$',
        r'(?:update|edit|rename)\s+(?:the\s+)?task(?:\s+(?:called|named|titled))?\s+(.+)$',
        r'(?:mark|complete|finish)\s+(.+?)(?:\s+as\s+(?:done|complete|completed))?$',
    ]
    for pattern in patterns:
        match = re.search(pattern, message.strip(), re.IGNORECASE)
        if match:
            title = match.group(1).strip(' .')
            if title:
                return title
    return None


def _fallback_task_actions(user_message: str, tasks: list[dict]) -> list[dict]:
    msg = user_message.strip()
    lower = msg.lower()
    title = _extract_task_title(msg)

    if any(w in lower for w in ("create", "add task", "new task")) and title:
        action = {"action": "create", "title": title}
        if "high priority" in lower or "urgent" in lower:
            action["priority"] = 3
        elif "low priority" in lower:
            action["priority"] = 1
        return [action]

    if any(w in lower for w in ("delete", "remove")) and "task" in lower:
        task = _find_task_by_reference(tasks, title or msg)
        if task:
            return [{"action": "delete", "id": task["id"]}]
        return []

    if any(w in lower for w in ("complete", "mark", "finish", "done")) and title:
        task = _find_task_by_reference(tasks, title)
        if task:
            return [{"action": "update", "id": task["id"], "is_completed": True}]

    if any(w in lower for w in ("update", "edit", "rename")) and title:
        task = _find_task_by_reference(tasks, title)
        if task:
            update = {"action": "update", "id": task["id"]}
            rename_match = re.search(
                r'(?:rename|update|edit)\s+(?:the\s+)?task(?:\s+(?:called|named|titled))?\s+.+?\s+to\s+(.+)$',
                msg,
                re.IGNORECASE,
            )
            if rename_match:
                update["title"] = rename_match.group(1).strip(' ."\'')
            return [update]

    return []


def _fallback_navigate(user_message: str, tasks: list[dict]) -> dict:
    """Keyword-based fallback when OpenAI is unavailable."""
    msg = user_message.lower()
    today = date.today()

    task_actions = _fallback_task_actions(user_message, tasks)
    if task_actions:
        action_type = task_actions[0].get("action")
        if action_type == "create":
            title = task_actions[0].get("title", "your task")
            return {
                "message": f'Creating "{title}" in your task list now.',
                "links": [{"label": "View Tasks", "url": "/"}],
                "redirect_url": None,
                "task_actions": task_actions,
            }
        if action_type == "update":
            completed = task_actions[0].get("is_completed")
            if completed is True:
                message = "Marking that task as complete."
            else:
                message = "Updating that task now."
            return {
                "message": message,
                "links": [{"label": "View Tasks", "url": "/"}],
                "redirect_url": None,
                "task_actions": task_actions,
            }
        if action_type == "delete":
            return {
                "message": "Deleting that task from your list.",
                "links": [{"label": "View Tasks", "url": "/"}],
                "redirect_url": None,
                "task_actions": task_actions,
            }

    if any(w in msg for w in ("calendar", "schedule", "due date")):
        return {
            "message": "Your calendar shows all tasks organized by due date. Head there to see what's coming up.",
            "links": [{"label": "Open Calendar", "url": "/calendar/"}],
            "redirect_url": "/calendar/" if "take me" in msg or "go to" in msg else None,
        }

    if any(w in msg for w in ("create", "new task", "add task")):
        return {
            "message": "Tell me what to create, for example: create a task called Buy groceries.",
            "links": [{"label": "Create Task", "url": "/create/"}],
            "redirect_url": "/create/" if "take me" in msg or "go to" in msg else None,
            "task_actions": [],
        }

    if any(w in msg for w in ("overdue", "late", "past due")):
        overdue = [
            t for t in tasks
            if t.get("due_date") and not t.get("is_completed")
            and date.fromisoformat(t["due_date"]) < today
        ]
        if overdue:
            names = ", ".join(f'"{t["title"]}"' for t in overdue[:5])
            links = [{"label": f'Edit: {t["title"][:30]}', "url": f'/edit/{t["id"]}/'} for t in overdue[:3]]
            links.append({"label": "View Calendar", "url": "/calendar/"})
            return {
                "message": f"You have {len(overdue)} overdue task(s): {names}.",
                "links": links,
                "redirect_url": None,
            }
        return {
            "message": "Great news — you have no overdue tasks!",
            "links": [{"label": "View Active Tasks", "url": "/?status=active"}],
            "redirect_url": None,
        }

    if any(w in msg for w in ("active", "incomplete", "pending", "todo")):
        active = [t for t in tasks if not t.get("is_completed")]
        return {
            "message": f"You have {len(active)} active task(s).",
            "links": [{"label": "View Active Tasks", "url": "/?status=active"}],
            "redirect_url": "/?status=active" if "take me" in msg or "show me" in msg else None,
        }

    if "completed" in msg or "finished" in msg or (
        "done" in msg and not any(w in msg for w in ("mark", "complete", "finish"))
    ):
        completed = [t for t in tasks if t.get("is_completed")]
        return {
            "message": f"You have {len(completed)} completed task(s). Nice work!",
            "links": [{"label": "View Completed", "url": "/?status=completed"}],
            "redirect_url": None,
        }

    if any(w in msg for w in ("task list", "all tasks", "my tasks", "home")):
        return {
            "message": "Here's your task list where you can view, filter, and manage everything.",
            "links": [{"label": "Go to Tasks", "url": "/"}],
            "redirect_url": "/" if "take me" in msg or "go to" in msg else None,
        }

    if any(w in msg for w in ("high priority", "urgent", "important")):
        high = [t for t in tasks if t.get("priority") == 3 and not t.get("is_completed")]
        if high:
            names = ", ".join(f'"{t["title"]}"' for t in high[:5])
            links = [{"label": f'Edit: {t["title"][:30]}', "url": f'/edit/{t["id"]}/'} for t in high[:3]]
            return {
                "message": f"High priority tasks: {names}.",
                "links": links,
                "redirect_url": None,
            }
        return {
            "message": "No high-priority active tasks right now.",
            "links": [{"label": "View All Tasks", "url": "/"}],
            "redirect_url": None,
        }

    if any(w in msg for w in ("this week", "upcoming", "soon")):
        week_end = today + timedelta(days=7)
        upcoming = [
            t for t in tasks
            if t.get("due_date") and not t.get("is_completed")
            and today <= date.fromisoformat(t["due_date"]) <= week_end
        ]
        if upcoming:
            names = ", ".join(f'"{t["title"]}"' for t in upcoming[:5])
            return {
                "message": f"Due this week: {names}.",
                "links": [{"label": "Open Calendar", "url": "/calendar/"}],
                "redirect_url": None,
            }
        return {
            "message": "Nothing due in the next 7 days.",
            "links": [{"label": "Open Calendar", "url": "/calendar/"}],
            "redirect_url": None,
        }

    return {
        "message": (
            "I can help you navigate TaskTrackr! Try asking about your tasks, "
            "overdue items, or say \"take me to the calendar\"."
        ),
        "links": [
            {"label": "View Tasks", "url": "/"},
            {"label": "Calendar", "url": "/calendar/"},
            {"label": "Create Task", "url": "/create/"},
        ],
        "redirect_url": None,
        "task_actions": [],
    }


def _normalize_chat_result(result: dict) -> dict:
    result.setdefault("links", [])
    result.setdefault("redirect_url", None)
    result.setdefault("task_actions", [])
    if not isinstance(result.get("task_actions"), list):
        result["task_actions"] = []
    return result


def chat_navigate(
    user_message: str,
    tasks: list[dict],
    history: list[dict] | None = None,
) -> dict:
    """
    Process a navigation chat message. Returns dict with message, links, redirect_url.
    Falls back to keyword matching if OpenAI is unavailable.
    """
    if not os.environ.get("OPENAI_API_KEY"):
        return _normalize_chat_result(_fallback_navigate(user_message, tasks))

    client = _get_client()
    if not client:
        return _normalize_chat_result(_fallback_navigate(user_message, tasks))

    task_context = _build_task_context(tasks)
    messages = [{"role": "system", "content": SYSTEM_PROMPT + "\n\n" + task_context}]

    if history:
        for entry in history[-10:]:
            messages.append({"role": "user", "content": entry.get("user", "")})
            messages.append({"role": "assistant", "content": entry.get("assistant", "")})

    messages.append({"role": "user", "content": user_message})

    try:
        response = client.chat.completions.create(
            model="gpt-4.1-mini",
            messages=messages,
            max_tokens=400,
            temperature=0.3,
            response_format={"type": "json_object"},
        )
        raw = response.choices[0].message.content.strip()
        return _normalize_chat_result(_parse_ai_response(raw))
    except Exception:
        return _normalize_chat_result(_fallback_navigate(user_message, tasks))

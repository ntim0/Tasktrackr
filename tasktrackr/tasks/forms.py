from django import forms

from .models import Task

BOOTSTRAP_INPUT = {'class': 'form-control'}
BOOTSTRAP_SELECT = {'class': 'form-select'}
BOOTSTRAP_CHECK = {'class': 'form-check-input'}

DEFAULT_CATEGORIES = [
    'Work',
    'Personal',
    'School',
    'Health',
    'Finance',
    'Home',
    'Shopping',
    'Travel',
]

NEW_CATEGORY_VALUE = '__new__'


def get_category_choices():
    db_categories = (
        Task.objects.exclude(category='')
        .values_list('category', flat=True)
        .distinct()
    )
    all_cats = sorted(set(DEFAULT_CATEGORIES) | set(db_categories))
    return (
        [('', '— No category —')]
        + [(cat, cat) for cat in all_cats]
        + [(NEW_CATEGORY_VALUE, '+ Add new category')]
    )


class TaskForm(forms.ModelForm):
    category_select = forms.ChoiceField(
        choices=[],
        required=False,
        label='Category',
        widget=forms.Select(attrs=BOOTSTRAP_SELECT),
    )
    category_new = forms.CharField(
        required=False,
        max_length=100,
        label='New category name',
        widget=forms.TextInput(attrs={
            **BOOTSTRAP_INPUT,
            'placeholder': 'Type a new category name',
        }),
    )

    class Meta:
        model = Task
        fields = ['title', 'description', 'priority', 'due_date', 'is_completed']
        widgets = {
            'title': forms.TextInput(attrs=BOOTSTRAP_INPUT),
            'description': forms.Textarea(attrs={**BOOTSTRAP_INPUT, 'rows': 4}),
            'priority': forms.Select(attrs=BOOTSTRAP_SELECT),
            'due_date': forms.DateInput(attrs={**BOOTSTRAP_INPUT, 'type': 'date'}),
            'is_completed': forms.CheckboxInput(attrs=BOOTSTRAP_CHECK),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category_select'].choices = get_category_choices()

        if self.instance.pk and self.instance.category:
            cat = self.instance.category
            choice_values = {value for value, _ in self.fields['category_select'].choices}
            if cat in choice_values:
                self.initial['category_select'] = cat
            else:
                self.initial['category_select'] = NEW_CATEGORY_VALUE
                self.initial['category_new'] = cat

    def clean(self):
        cleaned = super().clean()
        selected = cleaned.get('category_select')
        new_category = (cleaned.get('category_new') or '').strip()

        if selected == NEW_CATEGORY_VALUE:
            if not new_category:
                self.add_error('category_new', 'Please enter a category name.')
            else:
                cleaned['category'] = new_category
        elif selected:
            cleaned['category'] = selected
        else:
            cleaned['category'] = ''

        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.category = self.cleaned_data.get('category', '')
        if commit:
            instance.save()
        return instance

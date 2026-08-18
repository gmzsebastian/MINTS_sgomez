from django import forms
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Submit, HTML


class QuickAddTargetForm(forms.Form):
    """
    Simple one-field form: paste a TNS name (e.g. 2024abc or AT2024abc) or a
    ZTF name (e.g. ZTF24aaaaaaa), and MINTS will look up coordinates and
    other info automatically via TNS / ALeRCE.
    """
    name = forms.CharField(
        label='TNS or ZTF name',
        max_length=64,
        widget=forms.TextInput(attrs={
            'placeholder': 'e.g. 2024abc or ZTF24aaaaaaa',
            'autofocus': 'autofocus',
            'class': 'form-control form-control-lg',
        }),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.form_class = 'mints-quick-add-form'
        self.helper.layout = Layout(
            HTML('<label class="form-label fw-semibold">Name</label>'),
            'name',
            Submit('submit', 'Look up & add target', css_class='btn btn-mints-primary mt-3'),
        )

from django import forms

from finance.models import normalize_iban, validate_iban

INPUT_CLASS = (
    'w-full rounded-xl border border-line bg-white px-4 py-3 text-sm text-ink '
    'outline-none focus:border-primary'
)


class BankAccountForm(forms.Form):
    iban = forms.CharField(
        label='شماره شبا',
        max_length=40,
        widget=forms.TextInput(attrs={
            'class': INPUT_CLASS,
            'dir': 'ltr',
            'placeholder': 'IR000000000000000000000000',
            'autocomplete': 'off',
            'inputmode': 'text',
        }),
    )
    owner_name = forms.CharField(
        label='نام صاحب حساب',
        max_length=150,
        widget=forms.TextInput(attrs={
            'class': INPUT_CLASS,
            'placeholder': 'همان نامی که بانک ثبت کرده است',
        }),
    )
    bank_name = forms.CharField(
        label='نام بانک (اختیاری)',
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={'class': INPUT_CLASS, 'placeholder': 'مثلاً ملی'}),
    )

    def clean_iban(self):
        iban = normalize_iban(self.cleaned_data['iban'])
        validate_iban(iban)
        return iban

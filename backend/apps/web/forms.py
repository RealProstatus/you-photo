"""Russian-language forms for the customer portal."""

from django import forms


class ConsentForm(forms.Form):
    """Collect consent to process personal data and photographs."""

    pdn_consent = forms.BooleanField(
        label="Согласен на обработку персональных данных и фотографий",
        error_messages={"required": "Для продолжения требуется согласие."},
    )


class RegistrationForm(ConsentForm):
    """Collect registration and photo-processing consent."""

    field_order = ("name", "email", "phone", "password", "password_confirm", "pdn_consent")
    name = forms.CharField(label="Имя", max_length=150)
    email = forms.EmailField(
        label="Электронная почта",
        max_length=254,
        error_messages={"invalid": "Введите действительный адрес электронной почты."},
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    phone = forms.CharField(
        label="Телефон",
        max_length=20,
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}),
    )
    password = forms.CharField(
        label="Пароль",
        min_length=8,
        strip=False,
        help_text="Не менее 8 символов.",
        error_messages={"min_length": "Пароль должен содержать не менее 8 символов."},
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password_confirm = forms.CharField(
        label="Повторите пароль",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    pdn_consent = forms.BooleanField(
        label="Согласен на обработку персональных данных и фотографий",
        error_messages={"required": "Для регистрации требуется согласие."},
    )

    def clean(self) -> dict:
        """Check that the password confirmation matches."""
        data = super().clean()
        password = data.get("password")
        confirmation = data.get("password_confirm")
        if password and confirmation and password != confirmation:
            self.add_error("password_confirm", "Пароли не совпадают.")
        return data


class LoginForm(forms.Form):
    """Collect credentials for email or phone authentication."""

    login = forms.CharField(
        label="Телефон или электронная почта",
        max_length=254,
        widget=forms.TextInput(attrs={"autocomplete": "username"}),
    )
    password = forms.CharField(
        label="Пароль",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

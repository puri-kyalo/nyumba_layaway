from decimal import Decimal
from django import forms
from .models import LayawayOrder, Product, normalize_ke_phone


class CheckoutForm(forms.Form):
    PLAN_CHOICES = [
        ("layaway", "Pay Small-by-Small (Layaway)"),
        ("full", "Pay Full Amount Now"),
    ]

    customer_name = forms.CharField(
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Mary Wanjiku"}),
    )
    phone = forms.CharField(
        max_length=20,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "07XX XXX XXX"}),
    )
    village = forms.CharField(
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Matuu / Kangundo"}),
    )
    chama_name = forms.CharField(
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Umoja Women Group (optional)"}),
    )
    payment_plan = forms.ChoiceField(
        choices=PLAN_CHOICES,
        initial="layaway",
        widget=forms.RadioSelect,
    )
    amount_today = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("100.00"),
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "50"}),
    )

    def __init__(self, *args, cart_total=Decimal("0.00"), **kwargs):
        super().__init__(*args, **kwargs)
        self.cart_total = Decimal(cart_total)

    def clean_phone(self):
        normalized = normalize_ke_phone(self.cleaned_data["phone"])
        if not normalized.startswith("254") or len(normalized) != 12:
            raise forms.ValidationError("Enter a valid Kenyan mobile number (e.g. 0712345678).")
        return normalized

    def clean(self):
        cleaned = super().clean()
        plan = cleaned.get("payment_plan")
        amount = cleaned.get("amount_today")
        if amount is None or self.cart_total <= 0:
            return cleaned

        min_deposit = (self.cart_total * Decimal("0.20")).quantize(Decimal("1.00"))
        if plan == "full" and amount != self.cart_total:
            self.add_error("amount_today", f"Full payment must equal KES {self.cart_total}.")
        elif plan == "layaway" and amount < min_deposit:
            self.add_error("amount_today", f"Minimum first deposit is KES {min_deposit}.")
        elif amount > self.cart_total:
            self.add_error("amount_today", f"Amount cannot exceed total (KES {self.cart_total}).")
        return cleaned


class InstallmentForm(forms.Form):
    amount = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("50.00"),
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "50"}),
    )
    phone = forms.CharField(
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "07XX XXX XXX"}),
    )

    def __init__(self, *args, max_balance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.max_balance = max_balance

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if self.max_balance is not None and amount > self.max_balance:
            raise forms.ValidationError(f"Cannot exceed remaining balance (KES {self.max_balance}).")
        return amount


class AssistedOrderForm(forms.ModelForm):
    initial_payment = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "50"}),
    )

    class Meta:
        model = LayawayOrder
        fields = ["customer_name", "phone", "village", "chama_name", "product", "quantity", "due_date"]
        widgets = {
            "customer_name": forms.TextInput(attrs={"class": "form-control"}),
            "phone": forms.TextInput(attrs={"class": "form-control", "placeholder": "07XX XXX XXX"}),
            "village": forms.TextInput(attrs={"class": "form-control"}),
            "chama_name": forms.TextInput(attrs={"class": "form-control"}),
            "product": forms.Select(attrs={"class": "form-select"}),
            "quantity": forms.NumberInput(attrs={"class": "form-control", "min": 1}),
            "due_date": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
        }


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = ["name", "category", "description", "price", "image", "is_available"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "description": forms.TextInput(attrs={"class": "form-control"}),
            "price": forms.NumberInput(attrs={"class": "form-control", "step": "50"}),
            "image": forms.ClearableFileInput(attrs={"class": "form-control"}),
        }
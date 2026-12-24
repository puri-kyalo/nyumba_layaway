import re
import uuid
from decimal import Decimal
from django.db import models
from django.utils import timezone


def normalize_ke_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("0") and len(digits) == 10:
        return "254" + digits[1:]
    if digits.startswith("254") and len(digits) == 12:
        return digits
    return digits


class Product(models.Model):
    CATEGORY_CHOICES = [
        ("Kitchenware", "Kitchenware"),
        ("Carpets", "Carpets"),
        ("Curtains", "Curtains"),
    ]

    name = models.CharField(max_length=140)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES, db_index=True)
    description = models.CharField(max_length=255, blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    image = models.ImageField(upload_to="products/", blank=True, null=True)
    is_available = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def min_deposit(self) -> Decimal:
        return (self.price * Decimal("0.20")).quantize(Decimal("1.00"))

    def __str__(self):
        return f"{self.name} (KES {self.price})"


class LayawayOrder(models.Model):
    STATUS_CHOICES = [
        ("in_progress", "In Progress"),
        ("ready_for_delivery", "Completed - Ready for Delivery"),
        ("delivered", "Delivered"),
    ]

    code = models.CharField(max_length=20, unique=True, editable=False)
    customer_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, db_index=True)
    village = models.CharField(max_length=120, db_index=True)
    chama_name = models.CharField(max_length=120, blank=True, default="Individual")

    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField(default=1)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    due_date = models.DateField()
    status = models.CharField(max_length=25, choices=STATUS_CHOICES, default="in_progress")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        self.phone = normalize_ke_phone(self.phone)
        if not self.code:
            self.code = f"ORD-{uuid.uuid4().hex[:6].upper()}"
        if not self.total_amount and self.product_id:
            self.total_amount = self.product.price * self.quantity
        if self.amount_paid >= self.total_amount and self.status == "in_progress":
            self.status = "ready_for_delivery"
        super().save(*args, **kwargs)

    @property
    def balance_remaining(self) -> Decimal:
        bal = self.total_amount - self.amount_paid
        return bal if bal > Decimal("0.00") else Decimal("0.00")

    @property
    def progress_percent(self) -> int:
        if self.total_amount <= 0:
            return 0
        return min(100, int((self.amount_paid / self.total_amount) * 100))

    def recalculate_from_payments(self):
        verified_sum = (
            self.payments.filter(verified=True).aggregate(total=models.Sum("amount"))["total"]
            or Decimal("0.00")
        )
        self.amount_paid = verified_sum
        if self.amount_paid >= self.total_amount and self.status == "in_progress":
            self.status = "ready_for_delivery"
        self.save(update_fields=["amount_paid", "status"])

    def __str__(self):
        return f"{self.code} - {self.customer_name}"


class InstallmentPayment(models.Model):
    METHOD_CHOICES = [
        ("MPESA", "M-Pesa"),
        ("CASH", "Cash / Agent"),
        ("PAYSTACK", "Paystack"),
    ]

    order = models.ForeignKey(LayawayOrder, related_name="payments", on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reference = models.CharField(max_length=64, unique=True)
    method = models.CharField(max_length=20, choices=METHOD_CHOICES, default="MPESA")
    verified = models.BooleanField(default=False)
    paid_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-paid_at"]

    def __str__(self):
        return f"{self.reference} - KES {self.amount}"
import hmac
import json
import logging
import os
import uuid
from datetime import timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .forms import AssistedOrderForm, CheckoutForm, InstallmentForm, ProductForm
from .models import InstallmentPayment, LayawayOrder, Product, normalize_ke_phone
from .services.payments import MpesaService
from .services.sms import send_receipt_sms

logger = logging.getLogger(__name__)


def _get_cart(request):
    return request.session.setdefault("cart", {})


def _cart_count(request):
    return sum(int(v) for v in _get_cart(request).values())


def _is_kenyan_phone(phone):
    return len(phone) == 12 and phone.startswith("254")


def _is_whole(amount):
    return amount == amount.to_integral_value()


def _cart_items_and_total(cart):
    products = Product.objects.filter(id__in=[int(k) for k in cart], is_available=True)
    items, total = [], Decimal("0.00")
    for p in products:
        qty = int(cart.get(str(p.id), 0))
        if qty > 0:
            subtotal = p.price * qty
            total += subtotal
            items.append({"product": p, "qty": qty, "subtotal": subtotal})
    return items, total


def _split_payment(amount, line_totals):
    """Share a whole-shilling payment across order lines without overpaying any line."""
    total = sum(line_totals)
    shares = [(amount * line / total).to_integral_value(ROUND_FLOOR) for line in line_totals]
    left = amount - sum(shares)
    for i, line in enumerate(line_totals):
        extra = min(left, (line - shares[i]).to_integral_value(ROUND_FLOOR))
        shares[i] += extra
        left -= extra
    return shares


def _record_verified_payment(order_id, amount, reference, method="MPESA"):
    with transaction.atomic():
        order = LayawayOrder.objects.select_for_update().get(pk=order_id)
        if InstallmentPayment.objects.filter(reference=reference).exists():
            return order, False
        InstallmentPayment.objects.create(
            order=order, amount=amount, reference=reference, method=method, verified=True
        )
        order.recalculate_from_payments()

    send_receipt_sms(
        order.phone,
        f"NYUMBA LAYAWAY: {order.code} payment of KES {amount} ({method}) received. "
        f"Paid: KES {order.amount_paid}/{order.total_amount}. "
        f"Bal: KES {order.balance_remaining}. Status: {order.get_status_display()}.",
    )
    return order, True


def shop_view(request):
    category = request.GET.get("category", "All")
    products = Product.objects.filter(is_available=True)
    if category != "All":
        products = products.filter(category=category)
    return render(request, "layaway/shop.html", {
        "products": products,
        "current_category": category,
        "categories": ["All", "Kitchenware", "Carpets", "Curtains"],
        "cart_count": _cart_count(request),
    })


@require_POST
def add_to_cart(request, product_id):
    product = get_object_or_404(Product, pk=product_id, is_available=True)
    cart = _get_cart(request)
    key = str(product.id)
    cart[key] = int(cart.get(key, 0)) + 1
    request.session.modified = True
    messages.success(request, f"Added {product.name} to cart.")

    back = request.META.get("HTTP_REFERER", "")
    if url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        return redirect(back)
    return redirect("shop")


@require_POST
def update_cart(request, product_id):
    action = request.POST.get("action")
    cart = _get_cart(request)
    key = str(product_id)
    qty = int(cart.get(key, 0))
    if action == "inc":
        cart[key] = qty + 1
    elif action == "remove" or (action == "dec" and qty <= 1):
        cart.pop(key, None)
    elif action == "dec":
        cart[key] = qty - 1
    request.session.modified = True
    return redirect("cart")


def cart_view(request):
    items, total = _cart_items_and_total(_get_cart(request))
    min_deposit = (total * Decimal("0.20")).to_integral_value(ROUND_CEILING)

    if request.method == "POST":
        if not items:
            messages.error(request, "Your cart is empty.")
            return redirect("shop")

        form = CheckoutForm(request.POST, cart_total=total)
        if form.is_valid() and not _is_whole(form.cleaned_data["amount_today"]):
            form.add_error("amount_today", "Enter whole shillings only.")

        if form.is_valid():
            cd = form.cleaned_data
            due_date = timezone.localdate() + timedelta(days=60)
            shares = _split_payment(cd["amount_today"], [i["subtotal"] for i in items])

            with transaction.atomic():
                orders = [
                    LayawayOrder.objects.create(
                        customer_name=cd["customer_name"],
                        phone=cd["phone"],
                        village=cd["village"],
                        chama_name=cd["chama_name"] or "Individual",
                        product=item["product"],
                        quantity=item["qty"],
                        total_amount=item["subtotal"],
                        due_date=due_date,
                    )
                    for item in items
                ]

            first = orders[0]
            stk = MpesaService().trigger_stk_push(
                phone=cd["phone"],
                amount=int(cd["amount_today"]),
                account_ref=first.code,
                description="Layaway order",
            )

            if stk["ok"]:
                for order, amt in zip(orders, shares):
                    if amt <= 0:
                        continue
                    ref = f"{stk['reference']}-{order.code}"
                    if stk["mock"]:
                        _record_verified_payment(order.id, amt, ref)
                    else:
                        InstallmentPayment.objects.create(order=order, amount=amt, reference=ref)
                messages.success(request, f"Order {first.code} created! {stk['message']}")
            else:
                messages.error(request, f"Order saved but not paid. {stk['message']} You can pay below.")

            request.session["cart"] = {}
            return redirect(f"/balance/?q={first.code}")
    else:
        form = CheckoutForm(initial={"amount_today": min_deposit}, cart_total=total)

    return render(request, "layaway/cart.html", {
        "items": items,
        "total": total,
        "min_deposit": min_deposit,
        "form": form,
        "cart_count": _cart_count(request),
    })


def balance_view(request):
    query = (request.GET.get("q") or "").strip()
    orders = LayawayOrder.objects.none()
    if query:
        lookup = Q(code__iexact=query)
        phone = normalize_ke_phone(query)
        if _is_kenyan_phone(phone):
            lookup |= Q(phone=phone)  # full number only
        orders = (
            LayawayOrder.objects.select_related("product")
            .prefetch_related("payments")
            .filter(lookup)
        )
    return render(request, "layaway/balance.html", {
        "query": query,
        "orders": orders,
        "cart_count": _cart_count(request),
    })


@require_POST
def pay_installment_view(request, code):
    order = get_object_or_404(LayawayOrder, code=code)
    back = f"/balance/?q={order.code}"
    form = InstallmentForm(request.POST, max_balance=order.balance_remaining)
    if not form.is_valid() or not _is_whole(form.cleaned_data["amount"]):
        messages.error(request, "Enter a whole amount of at least KES 50, within your balance.")
        return redirect(back)

    amount = form.cleaned_data["amount"]
    phone = normalize_ke_phone(form.cleaned_data["phone"] or order.phone)
    if not _is_kenyan_phone(phone):
        messages.error(request, "Enter a valid Kenyan mobile number.")
        return redirect(back)

    stk = MpesaService().trigger_stk_push(
        phone=phone, amount=int(amount), account_ref=order.code, description="Installment"
    )
    if not stk["ok"]:
        messages.error(request, stk["message"])
    elif stk["mock"]:
        _record_verified_payment(order.id, amount, stk["reference"])
        messages.success(request, f"Simulated M-Pesa payment of KES {amount} recorded for {order.code}.")
    else:
        InstallmentPayment.objects.get_or_create(
            reference=stk["reference"], defaults={"order": order, "amount": amount}
        )
        messages.info(request, "M-Pesa prompt sent to your phone. Enter your PIN to complete.")
    return redirect(back)


@staff_member_required
def admin_tracker_view(request):
    status_filter = request.GET.get("status") or "All"
    area_filter = (request.GET.get("area") or "All").strip()
    chama_filter = (request.GET.get("chama") or "All").strip()

    def choices(field):
        values = LayawayOrder.objects.values_list(field, flat=True)
        return sorted({v.strip() for v in values if v and v.strip()})

    orders = LayawayOrder.objects.select_related("product")
    if status_filter != "All":
        orders = orders.filter(status=status_filter)
    if area_filter != "All":
        orders = orders.filter(village__iexact=area_filter)
    if chama_filter != "All":
        orders = orders.filter(chama_name__iexact=chama_filter)

    assisted_form = AssistedOrderForm(prefix="as")
    product_form = ProductForm(prefix="np")

    if request.method == "POST":
        form_type = request.POST.get("form_type")
        if form_type == "assisted_order":
            assisted_form = AssistedOrderForm(request.POST, prefix="as")
            if assisted_form.is_valid():
                cd = assisted_form.cleaned_data
                total = cd["product"].price * cd["quantity"]
                if not _is_kenyan_phone(normalize_ke_phone(cd["phone"])):
                    messages.error(request, "Assisted order not saved: invalid phone number.")
                elif cd["quantity"] < 1:
                    messages.error(request, "Assisted order not saved: quantity must be at least 1.")
                else:
                    order = assisted_form.save(commit=False)
                    order.chama_name = cd["chama_name"] or "Individual"
                    order.total_amount = total
                    order.save()
                    initial = min(cd["initial_payment"], total)
                    if initial > 0:
                        ref = f"CASH-{uuid.uuid4().hex[:8].upper()}"
                        _record_verified_payment(order.id, initial, ref, method="CASH")
                    messages.success(request, f"Assisted order {order.code} saved.")
                    return redirect("admin_tracker")
            else:
                messages.error(request, f"Assisted order not saved. {assisted_form.errors.as_text()}")
        elif form_type == "add_product":
            product_form = ProductForm(request.POST, request.FILES, prefix="np")
            if product_form.is_valid():
                product_form.save()
                messages.success(request, "Product added to catalog.")
                return redirect("admin_tracker")
            messages.error(request, f"Product not added. {product_form.errors.as_text()}")

    totals = LayawayOrder.objects.aggregate(collected=Sum("amount_paid"), value=Sum("total_amount"))
    collected = totals["collected"] or Decimal("0.00")
    pending = max(Decimal("0.00"), (totals["value"] or Decimal("0.00")) - collected)

    return render(request, "layaway/admin_tracker.html", {
        "orders": orders,
        "status_filter": status_filter,
        "area_filter": area_filter,
        "chama_filter": chama_filter,
        "villages": choices("village"),
        "chamas": choices("chama_name"),
        "assisted_form": assisted_form,
        "product_form": product_form,
        "total_orders": LayawayOrder.objects.count(),
        "collected": collected,
        "pending": pending,
        "ready_count": LayawayOrder.objects.filter(status="ready_for_delivery").count(),
        "cart_count": _cart_count(request),
    })


@staff_member_required
@require_POST
def manual_payment_view(request, code):
    order = get_object_or_404(LayawayOrder, code=code)
    form = InstallmentForm(request.POST, max_balance=order.balance_remaining)
    if not form.is_valid():
        messages.error(request, "Invalid manual payment amount.")
        return redirect("admin_tracker")

    amount = form.cleaned_data["amount"]
    ref = f"AGENT-{uuid.uuid4().hex[:8].upper()}"
    _record_verified_payment(order.id, amount, ref, method="CASH")
    messages.success(request, f"Logged KES {amount} for {order.code}.")
    return redirect("admin_tracker")


@staff_member_required
@require_POST
def mark_delivered_view(request, code):
    order = get_object_or_404(LayawayOrder, code=code)
    if order.balance_remaining > 0:
        messages.error(request, f"Cannot mark {order.code} delivered while balance remains.")
        return redirect("admin_tracker")
    order.status = "delivered"
    order.save(update_fields=["status"])
    send_receipt_sms(order.phone, f"NYUMBA LAYAWAY: {order.code} delivered to {order.village}. Thank you!")
    messages.success(request, f"{order.code} marked as Delivered.")
    return redirect("admin_tracker")


@csrf_exempt
@require_POST
def mpesa_callback_view(request):
    # Only accept calls that carry the secret from MPESA_CALLBACK_URL
    secret = os.getenv("MPESA_CALLBACK_TOKEN", "")
    token = request.GET.get("token", "")
    if not secret or not hmac.compare_digest(token.encode(), secret.encode()):
        return HttpResponseForbidden("Forbidden")

    try:
        stk = json.loads(request.body.decode("utf-8"))["Body"]["stkCallback"]
        checkout_id = str(stk["CheckoutRequestID"])
        result_code = stk.get("ResultCode")
        if result_code != 0:
            return JsonResponse({"status": "ignored", "result_code": result_code})
        meta = {i["Name"]: i.get("Value") for i in stk["CallbackMetadata"]["Item"]}
        amount = Decimal(str(meta["Amount"]))
        receipt = str(meta["MpesaReceiptNumber"])
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return HttpResponseBadRequest("Invalid callback payload")

    with transaction.atomic():
        pending = list(InstallmentPayment.objects.select_for_update().filter(
            Q(reference=checkout_id) | Q(reference__startswith=f"{checkout_id}-"),
            verified=False,
        ))
        if not pending:
            return JsonResponse({"status": "nothing_pending"})
        if sum(p.amount for p in pending) != amount:
            logger.error("Amount mismatch for %s: received %s", checkout_id, amount)
            return JsonResponse({"status": "amount_mismatch"})
        for p in pending:
            p.reference = receipt if len(pending) == 1 else f"{receipt}-{p.order.code}"
            p.verified = True
            p.save(update_fields=["reference", "verified"])
            p.order.recalculate_from_payments()

    for p in pending:
        send_receipt_sms(
            p.order.phone,
            f"NYUMBA LAYAWAY: M-Pesa {receipt} (KES {p.amount}) confirmed for {p.order.code}. "
            f"Bal: KES {p.order.balance_remaining}.",
        )
    return JsonResponse({"status": "ok"})
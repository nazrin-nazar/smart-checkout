from collections import Counter
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, HttpResponseForbidden
from django.db import transaction
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.db.models import Sum, Count
from django.db.models.functions import TruncDate
from .models import Product, Order, OrderItem
from .forms import ProductForm
from decimal import Decimal, ROUND_HALF_UP
from datetime import timedelta
from functools import wraps
from io import BytesIO
import base64
import json
import qrcode


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapper(request, *args, **kwargs):
            user = request.user
            if user.is_superuser or user.groups.filter(name__in=roles).exists():
                return view(request, *args, **kwargs)
            return HttpResponseForbidden("You don't have permission for this page.")
        return wrapper
    return decorator


# ---------- Customer checkout ----------

def customer_entry(request):
    error = ''
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()[:100]
        phone = request.POST.get('phone', '').strip()
        if name and len(phone) == 10 and phone.isdigit():
            request.session['customer_name'] = name
            request.session['customer_phone'] = phone
            return redirect('checkout_page')
        error = 'Name-um 10 digit phone number-um kodukkuka'
    return render(request, 'products/enter.html', {'error': error})


def checkout_page(request):
    if not request.session.get('customer_name'):
        return redirect('customer_entry')
    return render(request, 'products/checkout.html')


def get_product(request, product_id):
    try:
        product = Product.objects.get(id=product_id, is_active=True)
    except Product.DoesNotExist:
        return JsonResponse({'error': 'Product not found or unavailable'}, status=404)

    return JsonResponse({
        'id': product.id,
        'name': product.name,
        'price': str(product.price),
        'stock': product.stock,
    })
def search_products(request):
    q = request.GET.get('q', '').strip()
    items = []
    if q:
        products = Product.objects.filter(
            name__icontains=q, is_active=True, stock__gt=0
        ).order_by('name')[:5]
        items = [{'id': p.id, 'name': p.name, 'price': str(p.price)} for p in products]
    return JsonResponse({'items': items})


@csrf_exempt
def complete_order(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST request required'}, status=405)

    body = json.loads(request.body)
    product_ids = body.get('product_ids', [])
    counts = Counter(product_ids)

    with transaction.atomic():
        products = {p.id: p for p in Product.objects.filter(id__in=counts.keys(), is_active=True)}

        for pid, qty in counts.items():
            product = products.get(pid)
            if product is None:
                return JsonResponse({'error': 'Product not found'}, status=404)
            if product.stock < qty:
                return JsonResponse(
                    {'error': f'Only {product.stock} left in stock for {product.name}'},
                    status=400
                )

        order = Order.objects.create(
            total_amount=0, status='pending',
            customer_name=request.session.get('customer_name', ''),
            customer_phone=request.session.get('customer_phone', ''),
        )
        total = 0

        for pid, qty in counts.items():
            product = products[pid]
            for _ in range(qty):
                OrderItem.objects.create(
                    order=order,
                    product=product,
                    price_at_purchase=product.price
                )
                total += product.price
            product.stock -= qty
            product.save(update_fields=['stock'])

        order.total_amount = total
        order.save()

    return JsonResponse({'order_id': order.id, 'total': str(total)})


def receipt_page(request, order_id):
    order = get_object_or_404(Order, id=order_id)
    two = Decimal('0.01')

    # Group the same product into one line with quantity
    lines = {}
    for item in order.items.select_related('product'):
        key = (item.product_id, item.price_at_purchase)
        if key not in lines:
            lines[key] = {
                'name': item.product.name,
                'price': item.price_at_purchase,
                'rate': item.product.gst_rate,
                'qty': 0,
                'subtotal': Decimal('0'),
            }
        lines[key]['qty'] += 1
        lines[key]['subtotal'] += item.price_at_purchase

    # GST per rate (prices are inclusive of GST)
    groups = {}
    for line in lines.values():
        rate = Decimal(line['rate'])
        taxable = (line['subtotal'] * 100 / (100 + rate)).quantize(two, rounding=ROUND_HALF_UP)
        tax = line['subtotal'] - taxable
        g = groups.setdefault(line['rate'], {
            'rate': rate,
            'half': rate / 2,
            'taxable': Decimal('0'),
            'tax': Decimal('0'),
        })
        g['taxable'] += taxable
        g['tax'] += tax

    summary = []
    for rate in sorted(groups):
        g = groups[rate]
        cgst = (g['tax'] / 2).quantize(two, rounding=ROUND_HALF_UP)
        sgst = g['tax'] - cgst
        summary.append({
            'rate': g['rate'],
            'half': g['half'],
            'taxable': g['taxable'],
            'cgst': cgst,
            'sgst': sgst,
        })

    buffer = BytesIO()
    qrcode.make(f'ORDER-{order.id}').save(buffer, format='PNG')
    bill_qr = base64.b64encode(buffer.getvalue()).decode()

    return render(request, 'products/receipt.html', {
        'order': order,
        'lines': list(lines.values()),
        'summary': summary,
        'total': order.total_amount,
        'bill_qr': bill_qr,
    })


def pay_online(request, pk):
    order = get_object_or_404(Order, pk=pk, status='pending')
    if request.method == 'POST':
        Order.objects.filter(pk=pk, status='pending').update(status='paid')
        return redirect(f'/receipt/{pk}/')
    return render(request, 'products/pay.html', {'order': order})


def recommendations(request, product_id):
    order_ids = OrderItem.objects.filter(
        product_id=product_id, order__status='paid'
    ).values('order_id')

    rows = (OrderItem.objects
            .filter(order_id__in=order_ids, product__is_active=True, product__stock__gt=0)
            .exclude(product_id=product_id)
            .values('product__name')
            .annotate(times=Count('order_id', distinct=True))
            .order_by('-times')[:3])

    return JsonResponse({'items': [r['product__name'] for r in rows]})


# ---------- Admin ----------

@role_required('Admin')
def manage_products(request):
    products = Product.objects.all().order_by('-is_active', 'name')
    return render(request, 'products/manage_products.html', {'products': products})


@role_required('Admin')
def product_add(request):
    form = ProductForm(request.POST or None)
    if form.is_valid():
        form.save()
        return redirect('manage_products')
    return render(request, 'products/product_form.html', {'form': form, 'title': 'Add Product'})


@role_required('Admin')
def product_edit(request, pk):
    product = get_object_or_404(Product, pk=pk)
    form = ProductForm(request.POST or None, instance=product)
    if form.is_valid():
        form.save()
        return redirect('manage_products')
    return render(request, 'products/product_form.html', {'form': form, 'title': f'Edit {product.name}'})


@role_required('Admin')
def product_toggle(request, pk):
    if request.method == 'POST':
        product = get_object_or_404(Product, pk=pk)
        product.is_active = not product.is_active
        product.save(update_fields=['is_active'])
    return redirect('manage_products')

@role_required('Admin')
def order_list(request):
    orders = Order.objects.order_by('-created_at')
    return render(request, 'products/order_list.html', {'orders': orders})
@role_required('Admin')
def sales_report(request):
    today = timezone.localdate()
    start = today - timedelta(days=6)
    paid = Order.objects.filter(status='paid')

    today_orders = paid.filter(created_at__date=today)
    month_orders = paid.filter(created_at__year=today.year, created_at__month=today.month)

    rows = (paid.filter(created_at__date__gte=start)
            .annotate(day=TruncDate('created_at'))
            .values('day')
            .annotate(total=Sum('total_amount'))
            .order_by('day'))
    totals = {r['day']: float(r['total']) for r in rows}
    days = [start + timedelta(days=i) for i in range(7)]

    best = (OrderItem.objects.filter(order__status='paid')
            .values('product_id', 'product__name')
            .annotate(qty=Count('id'), revenue=Sum('price_at_purchase'))
            .order_by('-qty')[:5])

    return render(request, 'products/sales_report.html', {
        'today_total': today_orders.aggregate(t=Sum('total_amount'))['t'] or 0,
        'today_count': today_orders.count(),
        'month_total': month_orders.aggregate(t=Sum('total_amount'))['t'] or 0,
        'labels': [d.strftime('%d %b') for d in days],
        'values': [totals.get(d, 0) for d in days],
        'best': best,
        'low_stock': Product.objects.filter(is_active=True, stock__lte=5).order_by('stock'),
    })


# ---------- Cashier ----------

def home_redirect(request):
    if request.user.groups.filter(name='Cashier').exists():
        return redirect('cashier_page')
    return redirect('manage_products')


@role_required('Cashier')
def cashier_page(request):
    orders = Order.objects.filter(status='pending').order_by('-created_at')
    return render(request, 'products/cashier.html', {'orders': orders})


@role_required('Cashier')
def verify_order(request, pk):
    order = get_object_or_404(Order, pk=pk)

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'exit':
            Order.objects.filter(pk=pk, status='paid', exit_verified=False).update(exit_verified=True)
            return redirect('verify_order', pk=pk)

        new_status = 'paid' if action == 'pay' else 'cancelled'
        with transaction.atomic():
            changed = Order.objects.filter(pk=pk, status='pending').update(
                status=new_status, exit_verified=(new_status == 'paid'))
            if changed and new_status == 'cancelled':
                for item in order.items.select_related('product'):
                    item.product.stock += 1
                    item.product.save(update_fields=['stock'])
        return redirect('cashier_page')

    items = (order.items.values('product__name', 'price_at_purchase')
             .annotate(qty=Count('id')))
    return render(request, 'products/verify_order.html', {'order': order, 'items': items})
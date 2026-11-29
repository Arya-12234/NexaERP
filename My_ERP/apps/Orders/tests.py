from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.AP.models import Bill
from apps.AR.models import Customer, Invoice, InvoiceLine
from apps.Finance.models import JournalEntry
from apps.Inventory.models import Category, FIFOLayer, Product, StockMovement, Warehouse, WarehouseInventory
from apps.Orders.models import (
    Delivery,
    DeliveryLine,
    PurchaseOrder,
    PurchaseOrderLine,
    Quotation,
    QuotationLine,
    SalesOrder,
    SalesOrderLine,
)
from apps.Purchase.models import Supplier
from apps.Users.tests import assert_protected, grant, make_user

ENDPOINTS = [
    ("get", "/api/orders/dashboard/", ("Orders.view_salesorder",)),
    ("get", "/api/orders/quotations/", ("Orders.view_quotation",)),
    ("post", "/api/orders/quotations/", ("Orders.add_quotation",)),
    ("get", "/api/orders/quotations/999999/", ("Orders.view_quotation",)),
    ("put", "/api/orders/quotations/999999/", ("Orders.change_quotation",)),
    ("patch", "/api/orders/quotations/999999/", ("Orders.change_quotation",)),
    ("post", "/api/orders/quotations/999999/send/", ("Orders.send_quotation",)),
    ("post", "/api/orders/quotations/999999/convert/", ("Orders.convert_quotation",)),
    ("get", "/api/orders/sales/", ("Orders.view_salesorder",)),
    ("post", "/api/orders/sales/", ("Orders.add_salesorder",)),
    ("get", "/api/orders/sales/999999/", ("Orders.view_salesorder",)),
    ("post", "/api/orders/sales/999999/confirm/", ("Orders.confirm_salesorder",)),
    ("post", "/api/orders/sales/999999/approve/", ("Orders.approve_salesorder",)),
    ("post", "/api/orders/sales/999999/process/", ("Orders.process_salesorder",)),
    ("post", "/api/orders/sales/999999/ship/", ("Orders.ship_salesorder",)),
    ("post", "/api/orders/sales/999999/deliver/", ("Orders.deliver_salesorder",)),
    ("post", "/api/orders/sales/999999/cancel/", ("Orders.cancel_salesorder",)),
    ("get", "/api/orders/purchases/", ("Orders.view_purchaseorder",)),
    ("post", "/api/orders/purchases/", ("Orders.add_purchaseorder",)),
    ("get", "/api/orders/purchases/999999/", ("Orders.view_purchaseorder",)),
    ("post", "/api/orders/purchases/999999/submit/", ("Orders.submit_purchaseorder",)),
    ("post", "/api/orders/purchases/999999/approve/", ("Orders.approve_purchaseorder",)),
    ("post", "/api/orders/purchases/999999/send/", ("Orders.send_purchaseorder",)),
    ("post", "/api/orders/purchases/999999/receive/", ("Orders.receive_purchaseorder",)),
    ("post", "/api/orders/purchases/999999/cancel/", ("Orders.cancel_purchaseorder",)),
    ("get", "/api/orders/deliveries/", ("Orders.view_delivery",)),
    ("post", "/api/orders/deliveries/", ("Orders.add_delivery",)),
    ("get", "/api/orders/deliveries/999999/", ("Orders.view_delivery",)),
    ("put", "/api/orders/deliveries/999999/", ("Orders.change_delivery",)),
    ("patch", "/api/orders/deliveries/999999/", ("Orders.change_delivery",)),
    ("post", "/api/orders/deliveries/999999/dispatch/", ("Orders.dispatch_delivery",)),
    ("post", "/api/orders/deliveries/999999/complete/", ("Orders.complete_delivery",)),
]


class OrdersPermissionTests(TestCase):
    def test_every_orders_endpoint(self):
        for method, url, perms in ENDPOINTS:
            with self.subTest(method=method, url=url):
                assert_protected(self, method, url, perms)

    def test_rejected_approval_does_not_change_status_or_create_an_invoice(self):
        order = SalesOrder.objects.create(
            customer="Ada Stores",
            order_date=date(2026, 3, 19),
            status=SalesOrder.Status.CONFIRMED,
        )
        before = Invoice.objects.count()
        denied = APIClient()
        user = make_user()
        content_type = ContentType.objects.get(app_label="Orders", model="salesorder")
        user.user_permissions.add(Permission.objects.get(content_type=content_type, codename="change_salesorder"))
        denied.force_authenticate(user=User.objects.get(pk=user.pk))
        for client in (APIClient(), denied):
            response = client.post(f"/api/orders/sales/{order.pk}/approve/", {}, format="json")
            self.assertIn(response.status_code, (401, 403))
        order.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.CONFIRMED)
        self.assertEqual(Invoice.objects.count(), before)
        self.assertIsNone(order.ar_invoice_id)

    def test_authorized_confirmation_changes_status(self):
        order = SalesOrder.objects.create(customer="Ada Stores", order_date=date(2026, 3, 19))
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "Orders.confirm_salesorder"))
        response = client.post(f"/api/orders/sales/{order.pk}/confirm/", {}, format="json")
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        order.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.CONFIRMED)

    def test_authorized_sales_order_processing_issues_stock_once(self):
        category = Category.objects.create(name="Paper")
        warehouse = Warehouse.objects.create(name="Nairobi", code="NBO")
        other_warehouse = Warehouse.objects.create(name="Mombasa", code="MSA")
        product = Product.objects.create(
            sku="PAPER-01",
            name="Paper",
            category=category,
            cost_price=Decimal("12.50"),
        )
        other_product = Product.objects.create(
            sku="PEN-01",
            name="Pen",
            category=category,
            cost_price=Decimal("3.00"),
        )
        self.assertEqual(product.valuation_method, Product.ValuationMethod.WAC)
        stock = WarehouseInventory.objects.create(
            product=product,
            warehouse=warehouse,
            quantity_on_hand=Decimal("10.00"),
        )
        other_stock = WarehouseInventory.objects.create(
            product=other_product,
            warehouse=other_warehouse,
            quantity_on_hand=Decimal("3.00"),
        )
        order = SalesOrder.objects.create(
            customer="Ada Stores",
            order_date=date(2026, 3, 19),
            status=SalesOrder.Status.APPROVED,
            warehouse=warehouse,
        )
        SalesOrderLine.objects.create(
            order=order,
            product=product,
            description="Paper",
            quantity=Decimal("4.00"),
            unit_price=Decimal("20.00"),
        )
        journals_before = JournalEntry.objects.count()
        fifo_before = FIFOLayer.objects.count()
        user = grant(make_user(), "Orders.process_salesorder")
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.post(f"/api/orders/sales/{order.pk}/process/", {}, format="json")
        self.assertEqual(response.data["status"], SalesOrder.Status.PROCESSING)
        self.assertEqual(response.data["detail"], f"{order.order_number} is now Processing.")
        self.assertEqual(response.data["stock_errors"], [])
        order.refresh_from_db()
        stock.refresh_from_db()
        other_stock.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.PROCESSING)
        self.assertEqual(stock.quantity_on_hand, Decimal("6.00"))
        self.assertEqual(stock.quantity_available, Decimal("6.00"))
        self.assertEqual(other_stock.quantity_on_hand, Decimal("3.00"))
        self.assertEqual(product.cost_price, Decimal("12.50"))
        self.assertEqual(JournalEntry.objects.count(), journals_before)
        self.assertEqual(FIFOLayer.objects.count(), fifo_before)
        movement = StockMovement.objects.get(source_ref=order.order_number)
        self.assertEqual(movement.movement_type, StockMovement.MovementType.ISSUE)
        self.assertEqual(movement.product_id, product.pk)
        self.assertEqual(movement.warehouse_id, warehouse.pk)
        self.assertEqual(movement.quantity, Decimal("4.00"))
        self.assertEqual(movement.unit_cost, Decimal("12.50"))
        self.assertEqual(movement.total_cost, Decimal("50.00"))
        self.assertEqual(movement.quantity_before, Decimal("10.00"))
        self.assertEqual(movement.quantity_after, Decimal("6.00"))
        self.assertIsNone(movement.journal_entry_id)
        self.assertEqual(movement.created_by_id, user.pk)

        again = client.post(f"/api/orders/sales/{order.pk}/process/", {}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.data["detail"], "Order must be Approved before processing.")
        stock.refresh_from_db()
        self.assertEqual(stock.quantity_on_hand, Decimal("6.00"))
        self.assertEqual(StockMovement.objects.filter(source_ref=order.order_number).count(), 1)
        self.assertEqual(FIFOLayer.objects.count(), fifo_before)
        self.assertEqual(JournalEntry.objects.count(), journals_before)

    def test_authorized_sales_order_approval_creates_draft_invoice_when_customer_is_linked(self):
        journals_before = JournalEntry.objects.count()
        invoices_before = Invoice.objects.count()
        unlinked = SalesOrder.objects.create(
            customer="Walk-in",
            order_date=date(2026, 3, 19),
            status=SalesOrder.Status.CONFIRMED,
            subtotal=Decimal("10.00"),
            vat_amount=Decimal("1.60"),
            total_amount=Decimal("11.60"),
        )
        user = grant(make_user(), "Orders.approve_salesorder")
        client = APIClient()
        client.force_authenticate(user=user)
        unlinked_response = client.post(f"/api/orders/sales/{unlinked.pk}/approve/", {}, format="json")
        self.assertEqual(unlinked_response.data["status"], SalesOrder.Status.APPROVED)
        self.assertIsNone(unlinked_response.data["ar_invoice"])
        unlinked.refresh_from_db()
        self.assertEqual(unlinked.status, SalesOrder.Status.APPROVED)
        self.assertEqual(unlinked.approved_by_id, user.pk)
        self.assertIsNotNone(unlinked.approved_at)
        self.assertIsNone(unlinked.ar_invoice_id)
        self.assertIsNone(unlinked.journal_entry_id)
        self.assertEqual(Invoice.objects.count(), invoices_before)
        self.assertEqual(JournalEntry.objects.count(), journals_before)

        customer = Customer.objects.create(name="Ada Stores", payment_terms_days=30, credit_limit=Decimal("1000.00"))
        self.assertEqual(customer.outstanding_balance, 0)
        order = SalesOrder.objects.create(
            customer="Ada Stores",
            customer_email="ada@example.com",
            order_date=date(2026, 3, 19),
            status=SalesOrder.Status.CONFIRMED,
            ar_customer=customer,
            subtotal=Decimal("250.00"),
            vat_amount=Decimal("40.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("290.00"),
        )
        SalesOrderLine.objects.create(
            order=order,
            description="Paper",
            quantity=Decimal("2.00"),
            unit_price=Decimal("100.00"),
            vat_rate=Decimal("16.00"),
        )
        SalesOrderLine.objects.create(
            order=order,
            description="Pens",
            quantity=Decimal("1.00"),
            unit_price=Decimal("50.00"),
            vat_rate=Decimal("16.00"),
        )
        response = client.post(f"/api/orders/sales/{order.pk}/approve/", {}, format="json")
        self.assertEqual(response.data["status"], SalesOrder.Status.APPROVED)
        order.refresh_from_db()
        customer.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.APPROVED)
        self.assertEqual(order.approved_by_id, user.pk)
        self.assertIsNotNone(order.approved_at)
        self.assertIsNotNone(order.ar_invoice_id)
        self.assertEqual(response.data["ar_invoice"], order.ar_invoice.invoice_number)
        invoice = order.ar_invoice
        self.assertEqual(invoice.customer_id, customer.pk)
        self.assertEqual(invoice.status, Invoice.Status.DRAFT)
        self.assertEqual(invoice.invoice_type, Invoice.InvoiceType.INVOICE)
        self.assertEqual(invoice.subtotal, order.subtotal)
        self.assertEqual(invoice.vat_amount, order.vat_amount)
        self.assertEqual(invoice.discount_amount, Decimal("0.00"))
        self.assertEqual(invoice.total_amount, order.total_amount)
        self.assertEqual(invoice.due_date, invoice.invoice_date + timezone.timedelta(days=30))
        self.assertEqual(invoice.notes, f"Auto-created from {order.order_number}")
        self.assertIsNone(invoice.journal_entry_id)
        self.assertIsNone(order.journal_entry_id)
        invoice_lines = list(InvoiceLine.objects.filter(invoice=invoice).order_by("id"))
        order_lines = list(order.lines.order_by("id"))
        self.assertEqual(len(invoice_lines), 2)
        for source, copy in zip(order_lines, invoice_lines):
            self.assertEqual(copy.description, source.description)
            self.assertEqual(copy.quantity, source.quantity)
            self.assertEqual(copy.unit_price, source.unit_price)
            self.assertEqual(copy.vat_rate, source.vat_rate)
            self.assertIsNone(copy.gl_account_id)
            self.assertEqual(copy.line_total, source.line_total)
            self.assertEqual(copy.vat_amount, source.vat_amount)
        self.assertEqual(customer.outstanding_balance, 0)
        self.assertEqual(Invoice.objects.count(), invoices_before + 1)
        self.assertEqual(JournalEntry.objects.count(), journals_before)

    def test_authorized_quotation_conversion_copies_lines_into_confirmed_order(self):
        other_quotation = Quotation.objects.create(
            customer="Other Buyer",
            date=date(2026, 3, 1),
            valid_until=date(2026, 3, 31),
            status=Quotation.Status.DRAFT,
            total_amount=Decimal("15.00"),
        )
        other_order = SalesOrder.objects.create(
            customer="Other Buyer",
            order_date=date(2026, 3, 2),
            status=SalesOrder.Status.PENDING,
            total_amount=Decimal("15.00"),
        )
        quotation = Quotation.objects.create(
            customer="Ada Stores",
            customer_email="ada@example.com",
            customer_phone="0700000000",
            date=date(2026, 3, 1),
            valid_until=date(2026, 3, 31),
            status=Quotation.Status.SENT,
            discount_amount=Decimal("10.00"),
            notes="Deliver in March",
        )
        QuotationLine.objects.create(
            quotation=quotation,
            description="Paper",
            quantity=Decimal("2.00"),
            unit_price=Decimal("100.00"),
            vat_rate=Decimal("16.00"),
        )
        QuotationLine.objects.create(
            quotation=quotation,
            description="Pens",
            quantity=Decimal("3.00"),
            unit_price=Decimal("40.00"),
            vat_rate=Decimal("16.00"),
        )
        quotation.recalculate_totals()
        quotation.refresh_from_db()
        invoices_before = Invoice.objects.count()
        user = grant(make_user(), "Orders.convert_quotation")
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.post(f"/api/orders/quotations/{quotation.pk}/convert/", {}, format="json")
        self.assertEqual(response.status_code, 201)
        quotation.refresh_from_db()
        other_quotation.refresh_from_db()
        other_order.refresh_from_db()
        order = SalesOrder.objects.get(pk=response.data["order_id"])
        self.assertEqual(quotation.status, Quotation.Status.ACCEPTED)
        self.assertEqual(response.data["order_number"], order.order_number)
        self.assertEqual(response.data["detail"], f"Quotation {quotation.quotation_number} converted to Sales Order.")
        self.assertEqual(order.quotation_id, quotation.pk)
        self.assertEqual(order.status, SalesOrder.Status.CONFIRMED)
        self.assertEqual(order.customer, quotation.customer)
        self.assertEqual(order.customer_email, quotation.customer_email)
        self.assertEqual(order.customer_phone, quotation.customer_phone)
        self.assertEqual(order.subtotal, quotation.subtotal)
        self.assertEqual(order.vat_amount, quotation.vat_amount)
        self.assertEqual(order.discount_amount, quotation.discount_amount)
        self.assertEqual(order.total_amount, quotation.total_amount)
        self.assertEqual(order.notes, quotation.notes)
        self.assertEqual(order.created_by_id, user.pk)
        self.assertIsNone(order.ar_invoice_id)
        self.assertEqual(order.subtotal, Decimal("320.00"))
        self.assertEqual(order.vat_amount, Decimal("51.20"))
        self.assertEqual(order.total_amount, Decimal("361.20"))
        source_lines = list(quotation.lines.order_by("id"))
        copied_lines = list(order.lines.order_by("id"))
        self.assertEqual(len(copied_lines), 2)
        for source, copy in zip(source_lines, copied_lines):
            self.assertEqual(copy.description, source.description)
            self.assertEqual(copy.quantity, source.quantity)
            self.assertEqual(copy.unit_price, source.unit_price)
            self.assertEqual(copy.vat_rate, source.vat_rate)
            self.assertEqual(copy.line_total, source.line_total)
            self.assertEqual(copy.vat_amount, source.vat_amount)
        self.assertEqual(other_quotation.status, Quotation.Status.DRAFT)
        self.assertEqual(other_quotation.total_amount, Decimal("15.00"))
        self.assertEqual(other_order.status, SalesOrder.Status.PENDING)
        self.assertEqual(other_order.total_amount, Decimal("15.00"))
        self.assertEqual(Invoice.objects.count(), invoices_before)

    def test_authorized_purchase_order_receipt_marks_lines_received_without_stock_or_bills(self):
        category = Category.objects.create(name="Supplies")
        warehouse = Warehouse.objects.create(name="Kisumu", code="KSM")
        product = Product.objects.create(sku="BOX-01", name="Box", category=category, cost_price=Decimal("8.00"))
        stock = WarehouseInventory.objects.create(
            product=product,
            warehouse=warehouse,
            quantity_on_hand=Decimal("5.00"),
        )
        vendor = Supplier.objects.create(name="Ada Supplies", total_orders=4, total_spend=Decimal("80.00"))
        order = PurchaseOrder.objects.create(
            supplier=vendor.name,
            order_date=date(2026, 3, 19),
            status=PurchaseOrder.Status.SENT,
            warehouse=warehouse,
            total_amount=Decimal("100.00"),
        )
        PurchaseOrderLine.objects.create(
            order=order,
            product=product,
            description="Boxes",
            quantity=Decimal("4.00"),
            unit_cost=Decimal("20.00"),
        )
        PurchaseOrderLine.objects.create(
            order=order,
            product=product,
            description="Tape",
            quantity=Decimal("1.50"),
            unit_cost=Decimal("10.00"),
        )
        journals_before = JournalEntry.objects.count()
        bills_before = Bill.objects.count()
        fifo_before = FIFOLayer.objects.count()
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "Orders.receive_purchaseorder"))
        response = client.post(f"/api/orders/purchases/{order.pk}/receive/", {}, format="json")
        self.assertEqual(response.data["status"], PurchaseOrder.Status.RECEIVED)
        self.assertEqual(response.data["detail"], f"{order.order_number} fully received.")
        order.refresh_from_db()
        stock.refresh_from_db()
        vendor.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)
        self.assertEqual(order.received_date, timezone.now().date())
        self.assertIsNone(order.ap_bill_id)
        for line in order.lines.all():
            self.assertEqual(line.quantity_received, line.quantity)
        self.assertEqual(stock.quantity_on_hand, Decimal("5.00"))
        self.assertEqual(product.cost_price, Decimal("8.00"))
        self.assertEqual(vendor.total_orders, 4)
        self.assertEqual(vendor.total_spend, Decimal("80.00"))
        self.assertEqual(Bill.objects.count(), bills_before)
        self.assertEqual(JournalEntry.objects.count(), journals_before)
        self.assertEqual(FIFOLayer.objects.count(), fifo_before)
        self.assertEqual(StockMovement.objects.filter(source_ref=order.order_number).count(), 0)

    def test_authorized_delivery_dispatch_and_completion_updates_delivery_and_order(self):
        order = SalesOrder.objects.create(
            customer="Ada Stores",
            order_date=date(2026, 3, 19),
            status=SalesOrder.Status.PROCESSING,
        )
        order_line = SalesOrderLine.objects.create(
            order=order,
            description="Paper",
            quantity=Decimal("2.00"),
            unit_price=Decimal("100.00"),
            quantity_delivered=Decimal("0.00"),
        )
        delivery = Delivery.objects.create(sales_order=order, status=Delivery.Status.PENDING)
        delivery_line = DeliveryLine.objects.create(
            delivery=delivery,
            order_line=order_line,
            quantity=Decimal("2.00"),
        )
        other_order = SalesOrder.objects.create(
            customer="Other Buyer",
            order_date=date(2026, 3, 18),
            status=SalesOrder.Status.PENDING,
        )
        other_delivery = Delivery.objects.create(sales_order=other_order, status=Delivery.Status.PENDING)
        user = grant(make_user(), "Orders.dispatch_delivery", "Orders.complete_delivery")
        client = APIClient()
        client.force_authenticate(user=user)
        dispatched = client.post(f"/api/orders/deliveries/{delivery.pk}/dispatch/", {}, format="json")
        self.assertEqual(dispatched.data["status"], Delivery.Status.DISPATCHED)
        self.assertEqual(dispatched.data["detail"], f"{delivery.delivery_number} dispatched.")
        delivery.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(delivery.status, Delivery.Status.DISPATCHED)
        self.assertIsNotNone(delivery.dispatched_at)
        self.assertEqual(order.status, SalesOrder.Status.SHIPPED)
        self.assertIsNotNone(order.shipped_at)

        completed = client.post(f"/api/orders/deliveries/{delivery.pk}/complete/", {}, format="json")
        self.assertEqual(completed.data["status"], Delivery.Status.DELIVERED)
        self.assertEqual(completed.data["detail"], f"{delivery.delivery_number} completed — order delivered.")
        delivery.refresh_from_db()
        order.refresh_from_db()
        delivery_line.refresh_from_db()
        order_line.refresh_from_db()
        other_delivery.refresh_from_db()
        other_order.refresh_from_db()
        self.assertEqual(delivery.status, Delivery.Status.DELIVERED)
        self.assertIsNotNone(delivery.delivered_at)
        self.assertIsNotNone(delivery.dispatched_at)
        self.assertEqual(order.status, SalesOrder.Status.DELIVERED)
        self.assertIsNotNone(order.delivered_at)
        self.assertIsNotNone(order.shipped_at)
        self.assertEqual(delivery_line.quantity, Decimal("2.00"))
        self.assertEqual(order_line.quantity_delivered, Decimal("0.00"))
        self.assertEqual(other_delivery.status, Delivery.Status.PENDING)
        self.assertIsNone(other_delivery.dispatched_at)
        self.assertEqual(other_order.status, SalesOrder.Status.PENDING)
        self.assertIsNone(other_order.shipped_at)

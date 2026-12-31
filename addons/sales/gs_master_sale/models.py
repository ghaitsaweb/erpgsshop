from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from core.models import Company, Contact, Invoice, Product, SaleOrder, TimeStampedModel
from modules.organization.models import Branch


class SalesCustomerSegment(TimeStampedModel):
    class SegmentType(models.TextChoices):
        CATEGORY = "category", "Customer Category"
        RFM = "rfm", "RFM Segment"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_customer_segments")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    segment_type = models.CharField(max_length=12, choices=SegmentType.choices, default=SegmentType.CATEGORY)
    recency_score = models.PositiveIntegerField(default=0)
    frequency_score = models.PositiveIntegerField(default=0)
    monetary_score = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    customers = models.ManyToManyField(Contact, blank=True, related_name="sales_customer_segments")

    class Meta:
        ordering = ["company_id", "name", "pk"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="gs_sale_customer_segment_code")]

    def clean(self):
        super().clean()
        if self.segment_type == self.SegmentType.RFM and not all(
            0 <= score <= 5 for score in (self.recency_score, self.frequency_score, self.monetary_score)
        ):
            raise ValidationError("RFM scores must be between 0 and 5.")

    def __str__(self):
        return f"{self.code} · {self.name}"


class SalesProductCategory(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_product_categories")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    products = models.ManyToManyField(Product, blank=True, related_name="sales_product_categories")

    class Meta:
        ordering = ["company_id", "name", "pk"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="gs_sale_product_category_code")]

    def __str__(self):
        return f"{self.code} · {self.name}"


class SalesPricelist(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        TO_APPROVE = "to_approve", "Waiting for Approval"
        APPROVED = "approved", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"
        REJECTED = "rejected", "Rejected"

    class ProductSelection(models.TextChoices):
        VARIANT = "variant", "Variant"
        PRODUCT = "product", "Product"
        CATEGORY = "category", "Category"
        ALL = "all", "All Products"

    class AppliedTo(models.TextChoices):
        ALL = "all", "All Customers"
        CATEGORY = "category", "Customer Category"
        CUSTOMER = "customer", "Selected Customer"
        LOYALTY_TIER = "loyalty_tier", "Loyalty Tier"
        RFM = "rfm", "RFM Segment"

    class BasedOn(models.TextChoices):
        FIXED = "fixed", "Fixed Price"
        SALES = "sales", "Sales Price"
        COST = "cost", "Cost Price"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_pricelists")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    currency = models.CharField(max_length=3, default="IDR")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="sales_pricelists", blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    is_pinned = models.BooleanField(default=False)
    product_selection = models.CharField(max_length=16, choices=ProductSelection.choices, default=ProductSelection.VARIANT)
    config_mode = models.CharField(max_length=16, choices=(("simple", "Simple"), ("advanced", "Advanced")), default="simple")
    applied_to = models.CharField(max_length=16, choices=AppliedTo.choices, default=AppliedTo.ALL)
    based_on = models.CharField(max_length=12, choices=BasedOn.choices, default=BasedOn.FIXED)
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    min_quantity = models.DecimalField(max_digits=18, decimal_places=3, blank=True, null=True)
    min_margin = models.CharField(max_length=20, blank=True)
    max_margin = models.CharField(max_length=20, blank=True)
    fixed_price = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    sales_price = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    cost_price = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    surcharge = models.CharField(max_length=20, blank=True)
    price = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    message = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    customers = models.ManyToManyField(Contact, blank=True, related_name="sales_pricelists")
    customer_segments = models.ManyToManyField(SalesCustomerSegment, blank=True, related_name="sales_pricelists")
    products = models.ManyToManyField(Product, blank=True, related_name="sales_pricelists")
    product_categories = models.ManyToManyField(SalesProductCategory, blank=True, related_name="sales_pricelists")
    loyalty_tiers = models.ManyToManyField("SalesLoyaltyTier", blank=True, related_name="sales_pricelists")

    class Meta:
        ordering = ["company_id", "name", "pk"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="gs_sale_pricelist_code")]

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End Date cannot be earlier than Start Date."})
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "Branch must belong to the selected company."})

    def __str__(self):
        return f"{self.code} · {self.name}"


class SalesPricelistItem(TimeStampedModel):
    pricelist = models.ForeignKey(SalesPricelist, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_pricelist_items")
    min_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=1, validators=[MinValueValidator(Decimal("0.001"))])
    unit_price = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    based_on = models.CharField(max_length=12, choices=SalesPricelist.BasedOn.choices, default=SalesPricelist.BasedOn.FIXED)
    fixed_price = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    sales_price = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    cost_price = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    surcharge = models.CharField(max_length=20, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["pricelist_id", "product_id", "-min_quantity", "pk"]
        constraints = [models.UniqueConstraint(fields=["pricelist", "product", "min_quantity"], name="gs_sale_pricelist_item_tier")]

    def clean(self):
        super().clean()
        if self.product_id and self.pricelist_id and self.product.company_id != self.pricelist.company_id:
            raise ValidationError({"product": "Product and Pricelist must belong to the same company."})
        if self.discount_percent > 100:
            raise ValidationError({"discount_percent": "Discount cannot exceed 100%."})

    def __str__(self):
        return f"{self.pricelist} · {self.product}"


class SalesPromotion(TimeStampedModel):
    class DiscountType(models.TextChoices):
        PERCENT = "percent", "Percentage"
        FIXED = "fixed", "Fixed Amount"

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Confirmed"
        ACTIVE = "active", "Active"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_promotions")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="sales_promotions", blank=True, null=True)
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    sequence = models.PositiveIntegerField(default=1)
    is_pinned = models.BooleanField(default=False)
    discount_type = models.CharField(max_length=12, choices=DiscountType.choices, default=DiscountType.PERCENT)
    value = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    minimum_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    customer_target = models.CharField(max_length=16, choices=(("all", "All Customers"), ("segment", "Customer Category"), ("specific", "Specific Customers"), ("tier", "Tier Membership"), ("rfm", "RFM Segment")), default="all")
    quantity_basis = models.CharField(max_length=16, choices=(("line_uom", "Line Unit"), ("base_uom", "Base Quantity")), default="base_uom")
    quantity_rounding = models.CharField(max_length=12, choices=(("floor", "Round Down"), ("round", "Round Half Up"), ("ceil", "Round Up")), default="floor")
    quantity_group = models.CharField(max_length=16, choices=(("per_product", "Per Product"), ("unit_category", "Across Products")), default="per_product")
    minimum_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, validators=[MinValueValidator(Decimal("0"))])
    reward_type = models.CharField(max_length=20, choices=(("discount", "Discount"), ("free_product", "Free Product"), ("loyalty_points", "Loyalty Points")), default="discount")
    reward_value = models.DecimalField(max_digits=18, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    free_product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_promotions_as_reward", blank=True, null=True)
    voucher_code = models.CharField(max_length=80, blank=True)
    voucher_required = models.BooleanField(default=False)
    usage_limit = models.PositiveIntegerField(blank=True, null=True)
    used_count = models.PositiveIntegerField(default=0, editable=False)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    specific_customers = models.ManyToManyField(Contact, blank=True, related_name="sales_promotions")
    customer_segments = models.ManyToManyField(SalesCustomerSegment, blank=True, related_name="sales_promotions")
    loyalty_tiers = models.ManyToManyField("SalesLoyaltyTier", blank=True, related_name="sales_promotions")
    products = models.ManyToManyField(Product, blank=True, related_name="sales_promotions")
    product_categories = models.ManyToManyField(SalesProductCategory, blank=True, related_name="sales_promotions")

    class Meta:
        ordering = ["company_id", "name", "pk"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="gs_sale_promotion_code")]

    def is_available(self, amount, on_date=None, *, customer=None, quantity=0, product_ids=()):
        on_date = on_date or timezone.localdate()
        customer_ok = (
            self.customer_target == "all"
            or (
                customer is not None
                and (
                    (self.customer_target == "specific" and self.specific_customers.filter(pk=customer.pk).exists())
                    or (self.customer_target in {"segment", "rfm"} and self.customer_segments.filter(customers=customer.pk).exists())
                    or (self.customer_target == "tier" and self.loyalty_tiers.filter(
                        accounts__customer_id=customer.pk,
                    ).exists())
                )
            )
        )
        products = set(product_ids or ())
        product_scope = set(self.products.values_list("pk", flat=True))
        product_scope.update(
            self.product_categories.values_list("products__pk", flat=True)
        )
        product_ok = not product_scope or bool(products.intersection(product_scope))
        return bool(
            self.active
            and self.state in {self.State.CONFIRMED, self.State.ACTIVE}
            and (not self.start_date or self.start_date <= on_date)
            and (not self.end_date or self.end_date >= on_date)
            and (amount >= self.minimum_amount)
            and (quantity >= self.minimum_quantity)
            and (self.usage_limit is None or self.used_count < self.usage_limit)
            and customer_ok
            and product_ok
        )

    def clean(self):
        super().clean()
        errors = {}
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "End Date cannot be earlier than Start Date."
        if self.branch_id and self.branch.company_id != self.company_id:
            errors["branch"] = "Branch must belong to the selected company."
        if self.free_product_id and self.free_product.company_id != self.company_id:
            errors["free_product"] = "Reward product must belong to the selected company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.code} · {self.name}"


class SalesPromotionRule(TimeStampedModel):
    class RuleType(models.TextChoices):
        MINIMUM_AMOUNT = "minimum_amount", "Minimum Amount"
        MINIMUM_QUANTITY = "minimum_quantity", "Minimum Quantity"
        PRODUCT = "product", "Product"
        CUSTOMER_SEGMENT = "customer_segment", "Customer Segment"
        LOYALTY_TIER = "loyalty_tier", "Loyalty Tier"

    class Operator(models.TextChoices):
        ALL = "all", "All"
        ANY = "any", "Any"

    promotion = models.ForeignKey(SalesPromotion, on_delete=models.CASCADE, related_name="rules")
    sequence = models.PositiveIntegerField(default=10)
    rule_type = models.CharField(max_length=24, choices=RuleType.choices)
    operator = models.CharField(max_length=8, choices=Operator.choices, default=Operator.ALL)
    minimum_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    minimum_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_promotion_rules", blank=True, null=True)
    customer_segment = models.ForeignKey(SalesCustomerSegment, on_delete=models.PROTECT, related_name="sales_promotion_rules", blank=True, null=True)
    loyalty_tier = models.ForeignKey("SalesLoyaltyTier", on_delete=models.PROTECT, related_name="sales_promotion_rules", blank=True, null=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["promotion_id", "sequence", "pk"]

    def __str__(self):
        return f"{self.promotion} · {self.rule_type}"


class SalesPromotionCriterion(TimeStampedModel):
    class CriterionType(models.TextChoices):
        AMOUNT = "amount", "Order Amount"
        QUANTITY = "quantity", "Quantity"
        PRODUCT = "product", "Product"
        CATEGORY = "category", "Product Category"
        CUSTOMER = "customer", "Customer"
        SEGMENT = "segment", "Customer Segment"
        TIER = "tier", "Loyalty Tier"

    promotion = models.ForeignKey(SalesPromotion, on_delete=models.CASCADE, related_name="criteria")
    sequence = models.PositiveIntegerField(default=10)
    criterion_type = models.CharField(max_length=16, choices=CriterionType.choices)
    operator = models.CharField(max_length=12, default="gte")
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_promotion_criteria", blank=True, null=True)
    product_category = models.ForeignKey(SalesProductCategory, on_delete=models.PROTECT, related_name="sales_promotion_criteria", blank=True, null=True)
    customer = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="sales_promotion_criteria", blank=True, null=True)
    customer_segment = models.ForeignKey(SalesCustomerSegment, on_delete=models.PROTECT, related_name="sales_promotion_criteria", blank=True, null=True)
    loyalty_tier = models.ForeignKey("SalesLoyaltyTier", on_delete=models.PROTECT, related_name="sales_promotion_criteria", blank=True, null=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["promotion_id", "sequence", "pk"]


class SalesPromotionReward(TimeStampedModel):
    class RewardType(models.TextChoices):
        DISCOUNT = "discount", "Discount"
        FREE_PRODUCT = "free_product", "Free Product"
        LOYALTY_POINTS = "loyalty_points", "Loyalty Points"

    class ApplyOn(models.TextChoices):
        WHOLE_ORDER = "whole_order", "Whole Order"
        CHEAPEST = "cheapest", "Cheapest Eligible Line"
        SPECIFIC = "specific", "Specific Products"

    promotion = models.ForeignKey(SalesPromotion, on_delete=models.CASCADE, related_name="rewards")
    sequence = models.PositiveIntegerField(default=10)
    reward_type = models.CharField(max_length=20, choices=RewardType.choices, default=RewardType.DISCOUNT)
    apply_on = models.CharField(max_length=16, choices=ApplyOn.choices, default=ApplyOn.WHOLE_ORDER)
    discount_type = models.CharField(max_length=12, choices=SalesPromotion.DiscountType.choices, default=SalesPromotion.DiscountType.PERCENT)
    value = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    max_discount_amount = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    points = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    free_product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_promotion_rewards", blank=True, null=True)
    free_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=1)
    products = models.ManyToManyField(Product, blank=True, related_name="sales_promotion_reward_scopes")
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["promotion_id", "sequence", "pk"]


class SalesPromotionVoucher(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        USED = "used", "Used"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"

    promotion = models.ForeignKey(SalesPromotion, on_delete=models.CASCADE, related_name="vouchers")
    batch = models.ForeignKey("SalesPromotionVoucherBatch", on_delete=models.PROTECT, related_name="vouchers", blank=True, null=True)
    code = models.CharField(max_length=80, unique=True)
    customer = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="sales_promotion_vouchers", blank=True, null=True)
    state = models.CharField(max_length=12, choices=State.choices, default=State.ACTIVE)
    valid_from = models.DateField(blank=True, null=True)
    valid_to = models.DateField(blank=True, null=True)
    usage_limit = models.PositiveIntegerField(default=1)
    used_count = models.PositiveIntegerField(default=0, editable=False)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["promotion_id", "code", "pk"]

    def clean(self):
        super().clean()
        errors = {}
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            errors["valid_to"] = "Voucher expiry cannot be earlier than its start date."
        if self.customer_id and self.promotion_id and self.customer.company_id != self.promotion.company_id:
            errors["customer"] = "Voucher customer must belong to the Promotion company."
        if errors:
            raise ValidationError(errors)

    def is_available(self, customer=None, on_date=None):
        on_date = on_date or timezone.localdate()
        return bool(
            self.active
            and self.state == self.State.ACTIVE
            and (not self.customer_id or (customer is not None and self.customer_id == customer.pk))
            and (not self.valid_from or self.valid_from <= on_date)
            and (not self.valid_to or self.valid_to >= on_date)
            and self.used_count < self.usage_limit
        )

    def __str__(self):
        return self.code


class SalesPromotionVoucherBatch(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    promotion = models.ForeignKey(SalesPromotion, on_delete=models.CASCADE, related_name="voucher_batches")
    name = models.CharField(max_length=120)
    code_prefix = models.CharField(max_length=20)
    quantity = models.PositiveIntegerField(default=0)
    generated_count = models.PositiveIntegerField(default=0, editable=False)
    state = models.CharField(max_length=12, choices=State.choices, default=State.DRAFT)
    valid_from = models.DateField(blank=True, null=True)
    valid_to = models.DateField(blank=True, null=True)
    usage_limit = models.PositiveIntegerField(default=1)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.promotion} · {self.name}"


class SalesPromotionVoucherUsage(TimeStampedModel):
    voucher = models.ForeignKey(SalesPromotionVoucher, on_delete=models.PROTECT, related_name="usages")
    order = models.ForeignKey(SaleOrder, on_delete=models.PROTECT, related_name="promotion_voucher_usages")
    customer = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="sales_promotion_voucher_usages", blank=True, null=True)
    used_at = models.DateTimeField(default=timezone.now)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-used_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["voucher", "order"], name="gs_sale_promotion_voucher_order")]


class SalesLoyaltyProgram(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_loyalty_programs")
    program_code = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    points_per_currency = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("1"), validators=[MinValueValidator(Decimal("0"))])
    redemption_value = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("1"), validators=[MinValueValidator(Decimal("0"))])
    expiry_type = models.CharField(max_length=20, choices=(("never", "Never"), ("end_of_year", "End of Year"), ("fixed_days", "Fixed Days"), ("specific_date", "Specific Date")), default="never")
    expiry_days = models.PositiveIntegerField(default=0)
    expiry_duration_value = models.PositiveIntegerField(default=0)
    expiry_duration_unit = models.CharField(max_length=12, choices=(("days", "Days"), ("weeks", "Weeks"), ("months", "Months"), ("quarters", "Quarters"), ("years", "Years")), default="days")
    expiry_year_count = models.PositiveIntegerField(default=0)
    expiry_fixed_date = models.DateField(blank=True, null=True)
    expiry_warning_days = models.PositiveIntegerField(default=0)
    notify_email = models.BooleanField(default=False)
    notify_in_app = models.BooleanField(default=False)
    notification_template = models.CharField(max_length=120, blank=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    def clean(self):
        super().clean()
        if self.expiry_type == "specific_date" and not self.expiry_fixed_date:
            raise ValidationError({"expiry_fixed_date": "A fixed expiry date is required for Specific Date expiry."})
        if self.expiry_type == "fixed_days" and not (self.expiry_days or self.expiry_duration_value):
            raise ValidationError({"expiry_duration_value": "Set the expiry duration for Fixed Days expiry."})

    class Meta:
        ordering = ["company_id", "name", "pk"]

    def __str__(self):
        return self.name


class SalesLoyaltyTier(TimeStampedModel):
    program = models.ForeignKey(SalesLoyaltyProgram, on_delete=models.CASCADE, related_name="tiers")
    name = models.CharField(max_length=80)
    minimum_lifetime_points = models.DecimalField(max_digits=18, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    points_multiplier = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("1"), validators=[MinValueValidator(Decimal("0"))])
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["program_id", "-minimum_lifetime_points", "pk"]
        constraints = [models.UniqueConstraint(fields=["program", "name"], name="gs_sale_loyalty_tier_name")]

    def __str__(self):
        return f"{self.program} · {self.name}"


class SalesLoyaltyRule(TimeStampedModel):
    class Trigger(models.TextChoices):
        ORDER_AMOUNT = "order_amount", "Order Amount"
        PRODUCT_CATEGORY = "product_category", "Product Category"
        SPECIFIC_PRODUCT = "specific_product", "Specific Product"

    program = models.ForeignKey(SalesLoyaltyProgram, on_delete=models.CASCADE, related_name="rules")
    name = models.CharField(max_length=120)
    is_current = models.BooleanField(default=True)
    trigger = models.CharField(max_length=20, choices=Trigger.choices, default=Trigger.ORDER_AMOUNT)
    sequence = models.PositiveIntegerField(default=10)
    points_per_amount = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    spend_points = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    spend_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    category = models.ForeignKey(SalesProductCategory, on_delete=models.PROTECT, related_name="sales_loyalty_rules", blank=True, null=True)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_loyalty_rules", blank=True, null=True)
    points_bonus = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    min_order_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="IDR")
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["program_id", "sequence", "pk"]

    def __str__(self):
        return f"{self.program} · {self.name}"


class SalesLoyaltyReward(TimeStampedModel):
    class RewardType(models.TextChoices):
        DISCOUNT = "discount", "Discount"
        FREE_PRODUCT = "free_product", "Free Product"
        VOUCHER = "voucher", "Voucher"

    program = models.ForeignKey(SalesLoyaltyProgram, on_delete=models.CASCADE, related_name="rewards")
    name = models.CharField(max_length=120)
    points_cost = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    points_required = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    is_current = models.BooleanField(default=True)
    tier = models.ForeignKey(SalesLoyaltyTier, on_delete=models.PROTECT, related_name="rewards", blank=True, null=True)
    reward_type = models.CharField(max_length=16, choices=RewardType.choices, default=RewardType.DISCOUNT)
    value = models.DecimalField(max_digits=18, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    discount_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    max_discount_cap = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_loyalty_rewards", blank=True, null=True)
    voucher_prefix = models.CharField(max_length=20, blank=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["program_id", "name", "pk"]

    def clean(self):
        super().clean()
        if self.points_required is not None and self.points_required <= 0:
            raise ValidationError({"points_required": "Points Required must be positive."})
        if self.product_id and self.product.company_id != self.program.company_id:
            raise ValidationError({"product": "Reward product must belong to the Loyalty Program company."})

    def __str__(self):
        return f"{self.program} · {self.name}"


class SalesLoyaltyAccount(TimeStampedModel):
    program = models.ForeignKey(SalesLoyaltyProgram, on_delete=models.PROTECT, related_name="accounts")
    customer = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="sales_loyalty_accounts")
    points_balance = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    lifetime_points = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    tier = models.ForeignKey(SalesLoyaltyTier, on_delete=models.PROTECT, related_name="accounts", blank=True, null=True)
    points_expiry_date = models.DateField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["customer__name", "pk"]
        constraints = [models.UniqueConstraint(fields=["program", "customer"], name="gs_sale_loyalty_account")]

    def clean(self):
        super().clean()
        if self.customer_id and self.program_id and self.customer.company_id != self.program.company_id:
            raise ValidationError({"customer": "Customer and Loyalty Program must belong to the same company."})

    def __str__(self):
        return f"{self.customer} · {self.program}"


class SalesLoyaltyTransaction(TimeStampedModel):
    class TransactionType(models.TextChoices):
        EARN = "earn", "Earned"
        REDEEM = "redeem", "Redeemed"
        EXPIRE = "expire", "Expired"
        ADJUST = "adjust", "Adjusted"

    account = models.ForeignKey(SalesLoyaltyAccount, on_delete=models.PROTECT, related_name="transactions")
    order = models.ForeignKey(SaleOrder, on_delete=models.PROTECT, related_name="loyalty_transactions", blank=True, null=True)
    transaction_type = models.CharField(max_length=12, choices=TransactionType.choices)
    points = models.DecimalField(max_digits=18, decimal_places=2)
    points_remaining = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    expires_at = models.DateField(blank=True, null=True)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def save(self, *args, **kwargs):
        if self.transaction_type == self.TransactionType.EARN and not self.points_remaining and self.points > 0:
            self.points_remaining = self.points
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.account} · {self.transaction_type} · {self.points}"


class SalesTeam(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_teams")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="sales_teams", blank=True, null=True)
    code = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=120)
    leader = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="led_sales_teams", blank=True, null=True)
    parent_team = models.ForeignKey("self", on_delete=models.PROTECT, related_name="child_teams", blank=True, null=True)
    role = models.CharField(max_length=80, default="Sales")
    access_group = models.CharField(max_length=120, blank=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    product_categories = models.ManyToManyField(SalesProductCategory, blank=True, related_name="sales_teams")
    customer_segments = models.ManyToManyField(SalesCustomerSegment, blank=True, related_name="sales_teams")

    class Meta:
        ordering = ["company_id", "name", "pk"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="gs_sales_team_name")]

    def __str__(self):
        return self.name


class SalesTeamMember(TimeStampedModel):
    team = models.ForeignKey(SalesTeam, on_delete=models.CASCADE, related_name="members")
    salesperson = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_team_memberships")
    role = models.CharField(max_length=80, default="Salesperson")
    weightage = models.DecimalField(max_digits=8, decimal_places=2, default=100, validators=[MinValueValidator(Decimal("0"))])
    active = models.BooleanField(default=True)
    product_categories = models.ManyToManyField(SalesProductCategory, blank=True, related_name="sales_team_members")

    class Meta:
        ordering = ["team_id", "-weightage", "salesperson_id"]
        constraints = [models.UniqueConstraint(fields=["team", "salesperson"], name="gs_sales_team_member")]

    def __str__(self):
        return f"{self.team} · {self.salesperson}"


class SalesOrderSalesperson(TimeStampedModel):
    order = models.ForeignKey(SaleOrder, on_delete=models.CASCADE, related_name="sales_assignments")
    salesperson = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_order_assignments")
    team = models.ForeignKey(SalesTeam, on_delete=models.PROTECT, related_name="order_assignments", blank=True, null=True)
    role = models.CharField(max_length=80, default="Salesperson")
    weightage = models.DecimalField(max_digits=8, decimal_places=2, default=100, validators=[MinValueValidator(Decimal("0"))])

    class Meta:
        ordering = ["order_id", "-weightage", "salesperson_id"]
        constraints = [models.UniqueConstraint(fields=["order", "salesperson"], name="gs_sale_order_salesperson")]

    def clean(self):
        super().clean()

    def __str__(self):
        return f"{self.order} · {self.salesperson}"


class SalesCreditLimit(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_credit_limits")
    customer = models.OneToOneField(Contact, on_delete=models.PROTECT, related_name="sales_credit_limit")
    credit_limit = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    credit_hold = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["company_id", "customer__name", "pk"]

    def clean(self):
        super().clean()
        if self.customer_id and self.customer.company_id != self.company_id:
            raise ValidationError({"customer": "Customer must belong to the selected company."})

    def __str__(self):
        return f"{self.customer} · {self.credit_limit}"


class SalesCustomerTarget(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Confirmed"
        RUNNING = "running", "Running"
        CANCELLED = "cancelled", "Cancelled"
        CLOSED = "closed", "Closed"
        REWARDED = "rewarded", "Rewarded"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_customer_targets")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="sales_customer_targets", blank=True, null=True)
    target_code = models.CharField(max_length=32, blank=True)
    name = models.CharField(max_length=160, blank=True)
    customer = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="sales_targets", blank=True, null=True)
    salesperson = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_targets", blank=True, null=True)
    period_start = models.DateField()
    period_end = models.DateField()
    original_end_date = models.DateField(blank=True, null=True)
    closed_at = models.DateTimeField(blank=True, null=True, editable=False)
    target_amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    achieved_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    achieved_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    applied_to = models.CharField(max_length=16, choices=(("all", "All Customers"), ("specific", "Specific Customers"), ("category", "Customer Categories")), default="specific")
    achievement_source = models.CharField(max_length=16, choices=(("sale_order", "Confirmed Sale Orders"), ("invoice_paid", "Paid Invoices")), default="sale_order")
    achievement_measure = models.CharField(max_length=16, choices=(("amount", "Amount"), ("quantity", "Quantity Ordered")), default="amount")
    product_scope = models.CharField(max_length=16, choices=(("variant", "Selected Variants"), ("product", "Selected Products"), ("category", "Product Categories"), ("all", "All Products")), default="all")
    currency = models.CharField(max_length=3, default="IDR")
    reward_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    reward_voucher_code = models.CharField(max_length=80, blank=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    customers = models.ManyToManyField(Contact, blank=True, related_name="sales_target_memberships")
    customer_segments = models.ManyToManyField(SalesCustomerSegment, blank=True, related_name="sales_customer_targets")
    products = models.ManyToManyField(Product, blank=True, related_name="sales_customer_targets")
    product_categories = models.ManyToManyField(SalesProductCategory, blank=True, related_name="sales_customer_targets")

    class Meta:
        ordering = ["-period_start", "customer__name", "pk"]

    def clean(self):
        super().clean()
        errors = {}
        if self.period_end < self.period_start:
            errors["period_end"] = "Period End cannot be earlier than Period Start."
        if self.customer_id and self.customer.company_id != self.company_id:
            errors["customer"] = "Customer must belong to the selected company."
        if self.branch_id and self.branch.company_id != self.company_id:
            errors["branch"] = "Branch must belong to the selected company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.customer or 'All Customers'} · {self.period_start}"


class SalesCommissionPlan(TimeStampedModel):
    class TargetFor(models.TextChoices):
        SALESPERSON = "salesperson", "Salesperson"
        TEAM = "team", "Sales Team"

    class CommissionMode(models.TextChoices):
        PER_TRANSACTION = "per_transaction", "Per Transaction"
        PERIOD = "period", "Period Settlement"

    class BasedOn(models.TextChoices):
        REVENUE = "revenue", "Revenue"
        MARGIN = "margin", "Margin"
        COLLECTION = "collection", "Collection"
        VOLUME = "volume", "Volume"
        UNITS = "units", "Units"

    class ScopeType(models.TextChoices):
        ALL = "all", "All Products"
        PRODUCT = "product", "Products"
        CATEGORY = "product_category", "Product Categories"

    class RewardType(models.TextChoices):
        INVOICE_POSTED = "pct_invoice_posted", "% Invoice Posted"
        COLLECTION = "pct_collection", "% Collection"
        FIXED = "fixed", "Fixed Amount"
        PER_UNIT = "per_unit", "Per Unit"
        PER_SO = "per_so_percent", "% Sales Order"

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_commission_plans")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="sales_commission_plans", blank=True, null=True)
    program_code = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=120)
    rate_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0, validators=[MinValueValidator(Decimal("0"))])
    target_for = models.CharField(max_length=16, choices=TargetFor.choices, default=TargetFor.SALESPERSON)
    team = models.ForeignKey(SalesTeam, on_delete=models.PROTECT, related_name="commission_plans", blank=True, null=True)
    salesperson = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_commission_plans", blank=True, null=True)
    per_salesperson_commission = models.BooleanField(default=False)
    currency = models.CharField(max_length=3, default="IDR")
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    commission_mode = models.CharField(max_length=16, choices=CommissionMode.choices, default=CommissionMode.PER_TRANSACTION)
    based_on = models.CharField(max_length=16, choices=BasedOn.choices, default=BasedOn.REVENUE)
    scope_type = models.CharField(max_length=20, choices=ScopeType.choices, default=ScopeType.ALL)
    target_value = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    warning_percent = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    stretch_percent = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    target_achievement = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    reward_type = models.CharField(max_length=20, choices=RewardType.choices, default=RewardType.PER_SO)
    products = models.ManyToManyField(Product, blank=True, related_name="sales_commission_plans")
    product_categories = models.ManyToManyField(SalesProductCategory, blank=True, related_name="sales_commission_plans")
    state = models.CharField(max_length=12, choices=State.choices, default=State.DRAFT)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["company_id", "name", "pk"]

    def clean(self):
        super().clean()
        if self.rate_percent > 100:
            raise ValidationError({"rate_percent": "Commission rate cannot exceed 100%."})

    def __str__(self):
        return self.name


class SalesCommissionEntry(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        PAID = "paid", "Paid"
        REVERSED = "reversed", "Reversed"

    order = models.ForeignKey(SaleOrder, on_delete=models.PROTECT, related_name="commission_entries")
    salesperson = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_commission_entries")
    plan = models.ForeignKey(SalesCommissionPlan, on_delete=models.PROTECT, related_name="entries")
    source_type = models.CharField(max_length=24, default="sale_order")
    source_id = models.PositiveBigIntegerField(blank=True, null=True)
    idempotency_key = models.CharField(max_length=160, unique=True, blank=True, null=True)
    based_on = models.CharField(max_length=16, blank=True)
    reward_rate = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    base_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    commission_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)
    settled_at = models.DateTimeField(blank=True, null=True)
    reversed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["source_type", "source_id", "salesperson", "plan"], name="gs_sale_commission_source")]

    def save(self, *args, **kwargs):
        rate = self.reward_rate or self.plan.rate_percent
        self.commission_amount = (self.base_amount * rate / Decimal("100")).quantize(Decimal("0.01"))
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.order} · {self.salesperson} · {self.commission_amount}"


class SalesCommissionPlanLine(TimeStampedModel):
    plan = models.ForeignKey(SalesCommissionPlan, on_delete=models.CASCADE, related_name="lines")
    salesperson = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_commission_plan_lines", blank=True, null=True)
    team = models.ForeignKey(SalesTeam, on_delete=models.PROTECT, related_name="commission_plan_lines", blank=True, null=True)
    rate_percent = models.DecimalField(max_digits=7, decimal_places=4, blank=True, null=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["plan_id", "pk"]


class SalesCommissionTier(TimeStampedModel):
    plan = models.ForeignKey(SalesCommissionPlan, on_delete=models.CASCADE, related_name="tiers")
    threshold = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    reward_value = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    reward_type = models.CharField(max_length=20, choices=SalesCommissionPlan.RewardType.choices, blank=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["plan_id", "threshold", "pk"]


class SalesBlanketOrder(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        TO_APPROVE = "to_approve", "Waiting for Approval"
        CONFIRMED = "confirmed", "Confirmed"
        RUNNING = "running", "Running"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"
        REJECTED = "rejected", "Rejected"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_blanket_orders")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="sales_blanket_orders", blank=True, null=True)
    customer = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="sales_blanket_orders")
    code = models.CharField(max_length=80)
    name = models.CharField(max_length=160)
    order_type = models.ForeignKey("core.SaleOrderType", on_delete=models.PROTECT, related_name="sales_blanket_orders", blank=True, null=True)
    pricelist = models.ForeignKey(SalesPricelist, on_delete=models.PROTECT, related_name="blanket_orders", blank=True, null=True)
    date_start = models.DateField(default=timezone.localdate)
    date_end = models.DateField(blank=True, null=True)
    subtotal = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    untaxed_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    tax_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    discount_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    grand_total = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    quantity_control = models.CharField(max_length=16, choices=(("ordered", "Ordered Quantity"), ("released", "Released Quantity")), default="released")
    currency = models.CharField(max_length=3, default="IDR")
    payment_terms = models.CharField(max_length=120, blank=True)
    confirmed_at = models.DateTimeField(blank=True, null=True, editable=False)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="confirmed_sales_blanket_orders", blank=True, null=True, editable=False)
    rejected_at = models.DateTimeField(blank=True, null=True, editable=False)
    rejected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="rejected_sales_blanket_orders", blank=True, null=True, editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-date_start", "-pk"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="gs_sale_blanket_code")]

    def clean(self):
        super().clean()
        if self.date_end and self.date_end < self.date_start:
            raise ValidationError({"date_end": "End date cannot be earlier than Start date."})
        if self.customer_id and self.customer.company_id != self.company_id:
            raise ValidationError({"customer": "Customer must belong to the selected company."})
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "Branch must belong to the selected company."})
        if self.pricelist_id and self.pricelist.company_id != self.company_id:
            raise ValidationError({"pricelist": "Pricelist must belong to the selected company."})

    def __str__(self):
        return self.code


class SalesBlanketOrderLine(TimeStampedModel):
    blanket_order = models.ForeignKey(SalesBlanketOrder, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales_blanket_lines")
    description = models.CharField(max_length=200, blank=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=3, validators=[MinValueValidator(Decimal("0.001"))])
    released_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    unit_price = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    tax_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0, validators=[MinValueValidator(Decimal("0"))])
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["blanket_order_id", "pk"]

    @property
    def remaining_quantity(self):
        return max(self.quantity - self.released_quantity, Decimal("0"))

    def clean(self):
        super().clean()
        if self.product_id and self.blanket_order_id and self.product.company_id != self.blanket_order.company_id:
            raise ValidationError({"product": "Product must belong to the Blanket Order company."})
        if self.released_quantity > self.quantity:
            raise ValidationError({"released_quantity": "Released quantity cannot exceed Blanket quantity."})

    def __str__(self):
        return f"{self.blanket_order} · {self.product}"


class SalesBlanketRelease(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RELEASED = "released", "Released"
        CANCELLED = "cancelled", "Cancelled"

    blanket_order = models.ForeignKey(SalesBlanketOrder, on_delete=models.PROTECT, related_name="releases")
    sale_order = models.OneToOneField(SaleOrder, on_delete=models.PROTECT, related_name="blanket_release", blank=True, null=True)
    released_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_blanket_releases", blank=True, null=True)
    released_at = models.DateTimeField(blank=True, null=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RELEASED)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.blanket_order} · {self.sale_order or self.status}"


class SalesServiceOrder(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_PROGRESS = "in_progress", "In Progress"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="sales_service_orders")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="sales_service_orders", blank=True, null=True)
    customer = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="sales_service_orders")
    sale_order = models.ForeignKey(SaleOrder, on_delete=models.PROTECT, related_name="service_orders")
    code = models.CharField(max_length=80)
    name = models.CharField(max_length=160)
    template = models.CharField(max_length=120, blank=True)
    currency = models.CharField(max_length=3, default="IDR")
    priority = models.CharField(max_length=12, choices=(("low", "Low"), ("normal", "Normal"), ("high", "High"), ("urgent", "Urgent")), default="normal")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_service_orders", blank=True, null=True)
    scheduled_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-scheduled_date", "-pk"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="gs_sale_service_code")]

    def clean(self):
        super().clean()
        if self.customer_id and self.customer.company_id != self.company_id:
            raise ValidationError({"customer": "Customer must belong to the selected company."})
        if self.sale_order_id and self.sale_order.company_id != self.company_id:
            raise ValidationError({"sale_order": "Sales Order must belong to the selected company."})
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "Branch must belong to the selected company."})

    @property
    def phase_count(self):
        return self.phases.count()

    @property
    def completed_phase_count(self):
        return self.phases.filter(status=SalesServicePhase.Status.DONE).count()

    @property
    def phase_completion_percent(self):
        return (Decimal(self.completed_phase_count) / Decimal(self.phase_count) * Decimal("100")).quantize(Decimal("0.01")) if self.phase_count else Decimal("0")

    @property
    def payment_percent(self):
        try:
            invoice = self.sale_order.invoice_accounting.settlement_invoice
        except (AttributeError, Invoice.DoesNotExist):
            return Decimal("0")
        if not invoice.total:
            return Decimal("0")
        return (invoice.paid_amount / invoice.total * Decimal("100")).quantize(Decimal("0.01"))

    def __str__(self):
        return f"{self.code} · {self.name}"


class SalesServicePhase(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_PROGRESS = "in_progress", "In Progress"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    service_order = models.ForeignKey(SalesServiceOrder, on_delete=models.CASCADE, related_name="phases")
    sequence = models.PositiveIntegerField(default=10)
    name = models.CharField(max_length=160)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    planned_date = models.DateField(blank=True, null=True)
    started_date = models.DateField(blank=True, null=True)
    completed_date = models.DateField(blank=True, null=True)
    duration_days = models.PositiveIntegerField(default=0)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales_service_phases", blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["service_order_id", "sequence", "pk"]

    def __str__(self):
        return f"{self.service_order} · {self.name}"

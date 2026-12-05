"""Billing: plan changes, invoices and payment providers (manual invoice, Paystack, Stripe).

Paystack and Stripe are called over their REST APIs; webhooks are verified with each provider's signature scheme.
With DFRE_BILLING_PROVIDER=manual, an invoice is raised and DataForge staff mark it paid from the admin console.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta
from typing import Any, Optional

import httpx
from sqlalchemy import func, select

from .db import Invoice, Org, Subscription, User, Membership, session_scope, to_dict, utcnow
from .plans import plan, validate_modules
from .services import audit, emit, send_email
from .settings import get_settings


class BillingError(ValueError):
    pass


def price_for(plan_id: str, currency: str, interval: str) -> int:
    p = plan(plan_id)
    prices = p.get("prices") or {}
    if currency not in prices:
        raise BillingError(f"{p['name']} is not sold online in {currency}. Contact sales.")
    return int(prices[currency][interval])


def _invoice_number(s) -> str:
    n = (s.execute(select(func.count(Invoice.id))).scalar() or 0) + 1
    return f"DF-{utcnow():%Y%m}-{n:05d}"


def _period_end(interval: str):
    return utcnow() + (timedelta(days=365) if interval == "year" else timedelta(days=30))


def activate(s, org: Org, plan_id: str, modules: list[str], interval: str, provider: str, ref: str, amount: int, actor: str = "billing"):
    end = _period_end(interval)
    org.plan, org.modules, org.status, org.trial_ends_at = plan_id, modules, "active", None
    sub = s.execute(select(Subscription).where(Subscription.org_id == org.id, Subscription.provider_ref == ref)).scalar_one_or_none()
    if sub is None:
        sub = Subscription(org_id=org.id, plan=plan_id, interval=interval, currency=org.currency, amount_minor=amount, provider=provider, provider_ref=ref)
        s.add(sub)
    sub.status, sub.current_period_end = "active", end
    for old in s.execute(select(Subscription).where(Subscription.org_id == org.id, Subscription.status == "active", Subscription.provider_ref != ref)).scalars():
        old.status = "cancelled"
    inv = s.execute(select(Invoice).where(Invoice.org_id == org.id, Invoice.provider_ref == ref)).scalar_one_or_none()
    if inv is None:
        inv = Invoice(org_id=org.id, number=_invoice_number(s), currency=org.currency, amount_minor=amount, period_start=utcnow(), period_end=end,
                      lines=[{"description": f"{plan(plan_id)['name']} plan ({interval}ly)", "amount_minor": amount}], provider_ref=ref)
        s.add(inv)
    inv.status, inv.paid_at = "paid", utcnow()
    audit(s, org.id, actor, "billing.activated", plan_id, {"modules": modules, "interval": interval, "provider": provider, "ref": ref})
    emit("billing.activated", {"org_id": org.id, "plan": plan_id})


def start_checkout(org_id: str, plan_id: str, modules: list[str], interval: str, actor_email: str) -> dict[str, Any]:
    st = get_settings()
    if interval not in ("month", "year"):
        raise BillingError("interval must be month or year")
    p = plan(plan_id)
    if not p.get("self_serve"):
        raise BillingError("Enterprise is arranged with our team. Use Contact sales.")
    mods = validate_modules(plan_id, modules)
    with session_scope() as s:
        org = s.get(Org, org_id)
        amount = price_for(plan_id, org.currency, interval)
        ref = f"dfre_{org.id[:8]}_{int(time.time())}"
        meta = {"org_id": org.id, "plan": plan_id, "modules": mods, "interval": interval}
        provider = st.billing_provider
        if provider == "paystack":
            if not st.paystack_secret_key:
                raise BillingError("Paystack is not configured")
            r = httpx.post("https://api.paystack.co/transaction/initialize", timeout=20,
                           headers={"Authorization": f"Bearer {st.paystack_secret_key}"},
                           json={"email": actor_email, "amount": amount, "currency": org.currency, "reference": ref,
                                 "callback_url": f"{st.base_url}/app/settings/billing?ref={ref}", "metadata": meta})
            data = r.json()
            if not data.get("status"):
                raise BillingError(data.get("message") or "Paystack error")
            s.add(Subscription(org_id=org.id, plan=plan_id, interval=interval, currency=org.currency, amount_minor=amount, provider="paystack",
                               provider_ref=ref, status="pending"))
            return {"mode": "redirect", "url": data["data"]["authorization_url"], "reference": ref}
        if provider == "stripe":
            if not st.stripe_secret_key:
                raise BillingError("Stripe is not configured")
            form = {"mode": "subscription", "success_url": f"{st.base_url}/app/settings/billing?ref={ref}",
                    "cancel_url": f"{st.base_url}/app/settings/billing", "client_reference_id": ref, "customer_email": actor_email,
                    "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": org.currency.lower(),
                    "line_items[0][price_data][unit_amount]": str(amount),
                    "line_items[0][price_data][recurring][interval]": interval,
                    "line_items[0][price_data][product_data][name]": f"DataForge Real Estate - {p['name']}",
                    "metadata[org_id]": org.id, "metadata[plan]": plan_id, "metadata[modules]": ",".join(mods), "metadata[interval]": interval}
            r = httpx.post("https://api.stripe.com/v1/checkout/sessions", data=form, auth=(st.stripe_secret_key, ""), timeout=20)
            data = r.json()
            if r.status_code >= 400:
                raise BillingError(data.get("error", {}).get("message", "Stripe error"))
            s.add(Subscription(org_id=org.id, plan=plan_id, interval=interval, currency=org.currency, amount_minor=amount, provider="stripe",
                               provider_ref=ref, status="pending"))
            return {"mode": "redirect", "url": data["url"], "reference": ref}
        # manual invoicing (default): raise an invoice; access continues during trial, staff confirm payment
        inv = Invoice(org_id=org.id, number=_invoice_number(s), currency=org.currency, amount_minor=amount, period_start=utcnow(),
                      period_end=_period_end(interval), lines=[{"description": f"{p['name']} plan ({interval}ly)", "amount_minor": amount,
                                                                 "meta": meta}], provider_ref=ref)
        s.add(inv)
        s.add(Subscription(org_id=org.id, plan=plan_id, interval=interval, currency=org.currency, amount_minor=amount, provider="manual",
                           provider_ref=ref, status="pending"))
        if org.status == "trialing":
            org.plan, org.modules = plan_id, mods
        audit(s, org.id, actor_email, "billing.invoice_raised", inv.number, meta)
        out = {"mode": "invoice", "invoice": to_dict(inv), "reference": ref}
    send_email(actor_email, f"Invoice {out['invoice']['number']}", f"Your invoice for the {p['name']} plan is ready. Pay by bank transfer quoting "
                                                                     f"{out['invoice']['number']}. Bank details are on the invoice in Settings > Billing.")
    send_email(st.sales_notify_email, f"Invoice raised {out['invoice']['number']}", json.dumps(out["invoice"], default=str))
    return out


def confirm_reference(ref: str, actor: str = "billing") -> dict[str, Any]:
    """Verify a payment with the provider (or by staff for manual) and activate the plan."""
    st = get_settings()
    with session_scope() as s:
        sub = s.execute(select(Subscription).where(Subscription.provider_ref == ref)).scalar_one_or_none()
        if not sub:
            raise BillingError("Unknown payment reference")
        if sub.status == "active":
            return {"status": "active"}
        org = s.get(Org, sub.org_id)
        meta = {"plan": sub.plan, "interval": sub.interval}
        if sub.provider == "paystack":
            r = httpx.get(f"https://api.paystack.co/transaction/verify/{ref}", headers={"Authorization": f"Bearer {st.paystack_secret_key}"}, timeout=20)
            d = r.json().get("data") or {}
            if d.get("status") != "success" or int(d.get("amount", 0)) < sub.amount_minor:
                return {"status": d.get("status") or "pending"}
            meta = d.get("metadata") or meta
        elif sub.provider == "stripe":
            pass  # Stripe activation arrives by webhook (checkout.session.completed)
        mods = meta.get("modules") or org.modules
        if isinstance(mods, str):
            mods = mods.split(",")
        activate(s, org, sub.plan, list(mods), sub.interval, sub.provider, ref, sub.amount_minor, actor)
        return {"status": "active"}


def paystack_webhook(raw: bytes, signature: str) -> dict[str, Any]:
    st = get_settings()
    expected = hmac.new(st.paystack_secret_key.encode(), raw, hashlib.sha512).hexdigest()
    if not st.paystack_secret_key or not hmac.compare_digest(expected, signature or ""):
        raise BillingError("bad signature")
    ev = json.loads(raw)
    if ev.get("event") == "charge.success":
        return confirm_reference(ev["data"]["reference"], "paystack-webhook")
    return {"ignored": ev.get("event")}


def stripe_webhook(raw: bytes, header: str) -> dict[str, Any]:
    st = get_settings()
    parts = dict(p.split("=", 1) for p in (header or "").split(",") if "=" in p)
    t, v1 = parts.get("t", ""), parts.get("v1", "")
    expected = hmac.new(st.stripe_webhook_secret.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    if not st.stripe_webhook_secret or not hmac.compare_digest(expected, v1) or abs(time.time() - int(t or 0)) > 300:
        raise BillingError("bad signature")
    ev = json.loads(raw)
    if ev.get("type") == "checkout.session.completed":
        obj = ev["data"]["object"]
        ref = obj.get("client_reference_id")
        with session_scope() as s:
            sub = s.execute(select(Subscription).where(Subscription.provider_ref == ref)).scalar_one_or_none()
            if sub and sub.status != "active":
                org = s.get(Org, sub.org_id)
                md = obj.get("metadata") or {}
                activate(s, org, sub.plan, (md.get("modules") or ",".join(org.modules)).split(","), sub.interval, "stripe", ref, sub.amount_minor,
                         "stripe-webhook")
        return {"status": "active"}
    return {"ignored": ev.get("type")}


def change_modules(org_id: str, modules: list[str], actor: str) -> dict[str, Any]:
    with session_scope() as s:
        org = s.get(Org, org_id)
        mods = validate_modules(org.plan, modules)
        old = list(org.modules)
        org.modules = mods
        audit(s, org_id, actor, "plan.modules_changed", org.plan, {"from": old, "to": mods})
        return {"modules": mods}


def cancel(org_id: str, actor: str):
    with session_scope() as s:
        org = s.get(Org, org_id)
        for sub in s.execute(select(Subscription).where(Subscription.org_id == org_id, Subscription.status == "active")).scalars():
            sub.status = "cancelled"
        org.status = "cancelled"
        audit(s, org_id, actor, "billing.cancelled")

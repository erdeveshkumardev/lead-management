"""Tenant-validated mapping for verified Meta Form answers."""
from typing import Dict, Optional
from pydantic import BaseModel, Field
from fastapi import HTTPException

from app.core.database import get_document_by_id
from app.models.product import Product
from app.models.user import User
from app.services.lead_service import ASSIGNABLE_ROLES

TARGETS = ("full_name", "phone", "email", "company_name", "city", "state", "inquiry_message", "product_inquired")


class FormMapping(BaseModel):
    product_id: Optional[str] = Field(default=None, max_length=24)
    assignee_id: Optional[str] = Field(default=None, max_length=24)
    fields: Dict[str, str] = Field(default_factory=dict, max_length=8)


async def options(tid):
    products = await Product.get_motor_collection().find({"tenant_id": tid, "is_active": True},
        {"name": 1}).sort("name", 1).limit(501).to_list(length=501)
    staff = await User.get_motor_collection().find({"tenant_id": tid, "is_active": True,
        "role": {"$in": list(ASSIGNABLE_ROLES)}}, {"full_name": 1}).sort("full_name", 1).limit(501).to_list(length=501)
    return {"products": [{"id": str(p["_id"]), "name": p["name"]} for p in products[:500]],
            "staff": [{"id": str(u["_id"]), "name": u["full_name"]} for u in staff[:500]],
            "truncated": len(products) > 500 or len(staff) > 500}


async def validate(tid, mapping, questions, can_assign):
    if any(key not in TARGETS or not isinstance(source, str) or not source.strip() or len(source) > 150
           for key, source in mapping.fields.items()):
        raise HTTPException(400, "Invalid field mapping. Select a valid CRM field and Facebook question.")
    keys = {q["key"].lower() for q in questions}
    if mapping.fields and any(source.strip().lower() not in keys for source in mapping.fields.values()):
        raise HTTPException(400, "A mapped question is no longer available on this Form. Refresh Forms.")
    product = await get_document_by_id(Product, mapping.product_id) if mapping.product_id else None
    if mapping.product_id and (not product or product.tenant_id != tid or not product.is_active):
        raise HTTPException(400, "Mapped product is not active in this workspace.")
    if mapping.assignee_id and not can_assign:
        raise HTTPException(403, "Lead assignment permission is required for staff mapping.")
    user = await get_document_by_id(User, mapping.assignee_id) if mapping.assignee_id else None
    if mapping.assignee_id and (not user or user.tenant_id != tid or not user.is_active or user.role not in ASSIGNABLE_ROLES):
        raise HTTPException(400, "Mapped staff member is not eligible in this workspace.")
    return {"product_id": mapping.product_id, "assignee_id": mapping.assignee_id,
            "fields": {key: value.strip().lower() for key, value in mapping.fields.items()}}


async def apply(owner, dto, lead_obj):
    """Apply only trusted provider answers and active same-tenant references.
    Existing contact assignment remains unchanged in the duplicate path.
    """
    form = next((f for f in (owner.selected_forms or []) if f["id"] == dto.facebook_form_id), {})
    mapping = form.get("mapping") or {}
    answers = {}
    for field in lead_obj.get("field_data") or []:
        if not isinstance(field, dict) or not isinstance(field.get("values"), list):
            continue
        name = str(field.get("name") or "").strip().lower()
        values = [str(v) for v in field["values"] if isinstance(v, (str, int, float)) and str(v).strip()]
        if name and values:
            answers[name] = ", ".join(values)[:5000]
    for target, key in (mapping.get("fields") or {}).items():
        if target in TARGETS and key in answers:
            setattr(dto, target, answers[key])
    product = await get_document_by_id(Product, mapping.get("product_id"))
    if product and product.tenant_id == dto.tenant_id and product.is_active:
        dto.product_inquired = product.name
    user = await get_document_by_id(User, mapping.get("assignee_id"))
    if user and user.tenant_id == dto.tenant_id and user.is_active and user.role in ASSIGNABLE_ROLES:
        return str(user.id), user.full_name
    return None

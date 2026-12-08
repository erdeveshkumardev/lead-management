"""Support centre — staff see their reports, company admins their workspace, platform admins all."""
from typing import Literal, Optional
import re

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.deps import AuthContext, get_current_user
from app.core.rate_limiter import enforce
from app.models.tenant import Tenant
from app.models.user import User
from app.services import support_service as support

router = APIRouter(prefix="/support", tags=["Support"])
Category = Literal["functional", "technical", "integration", "performance", "other"]
Severity = Literal["low", "medium", "high", "critical"]
Status = Literal["open", "investigating", "waiting", "resolved"]
Module = Literal["leads", "kanban", "dashboard", "invoices", "products", "settings", "team", "masters", "meta", "communication", "other"]


class Report(BaseModel):
    title: str = Field(min_length=4, max_length=160)
    description: str = Field(min_length=10, max_length=3000)
    category: Category = "functional"
    severity: Severity = "medium"
    module: Module = "other"


class ClientEvent(BaseModel):
    event: Literal["network_error", "invalid_response", "functional_failure", "browser_error", "unhandled_rejection", "render_error"]
    module: Module = "other"


class TicketUpdate(BaseModel):
    status: Optional[Status] = None
    reply: Optional[str] = Field(default=None, min_length=1, max_length=1500)


def scope(ctx, tenant_id=None):
    if ctx.is_super_admin:
        if tenant_id and not ObjectId.is_valid(tenant_id):
            raise HTTPException(400, "Invalid company ID.")
        return {"tenant_id": tenant_id} if tenant_id else {}
    if tenant_id and tenant_id != ctx.tenant_id:
        raise HTTPException(403, "Access to another company's reports is not allowed.")
    query = {"tenant_id": ctx.tenant_id, "origin": "manual"}
    if ctx.role != "company_admin":
        query["actor_id"] = ctx.user_id
    return query


def view(row, ctx, names=None):
    if not row:
        raise HTTPException(404, "Support issue not found.")
    result = dict(row)
    result["id"] = result.pop("_id")
    result.pop("expires_at", None)
    if not ctx.is_super_admin:
        result.pop("samples", None)
        result.pop("route", None)
        result.pop("method", None)
    if names:
        result["company_name"] = names.get(row["tenant_id"], "Company")
    return result


@router.post("/capture", status_code=202)
async def capture_client(payload: ClientEvent, ctx: AuthContext = Depends(get_current_user)):
    if not ctx.is_super_admin:
        await support.capture(ctx.tenant_id, actor_id=ctx.user_id, actor_role=ctx.role, origin="frontend",
                              category="functional" if payload.event == "functional_failure" else "technical",
                              event=payload.event, module=payload.module)
    return {"status": "accepted"}


@router.post("/tickets", status_code=201)
async def create_ticket(payload: Report, ctx: AuthContext = Depends(get_current_user)):
    if ctx.is_super_admin:
        raise HTTPException(403, "Create company reports from a company workspace.")
    await enforce(f"support-manual:{ctx.user_id}", 10, 3600)
    row = await support.create_manual(ctx, payload.title, payload.description, payload.category, payload.severity, payload.module)
    return view(row, ctx)


@router.get("/tickets")
async def list_tickets(tenant_id: Optional[str] = None, status: Optional[Status] = None,
                       origin: Optional[Literal["manual", "backend", "frontend", "integration"]] = None,
                       severity: Optional[Severity] = None, search: Optional[str] = Query(None, max_length=100),
                       company: Optional[str] = Query(None, max_length=100),
                       skip: int = Query(0, ge=0, le=100000), limit: int = Query(25, ge=1, le=100),
                       ctx: AuthContext = Depends(get_current_user)):
    query = scope(ctx, tenant_id)
    if status:
        query["status"] = status
    if origin and ctx.is_super_admin:
        query["origin"] = origin
    if severity:
        query["severity"] = severity
    if search and search.strip():
        query["title"] = {"$regex": re.escape(search.strip()), "$options": "i"}
    if company and company.strip() and ctx.is_super_admin:
        matches = await Tenant.get_motor_collection().find(
            {"company_name": {"$regex": re.escape(company.strip()), "$options": "i"}}, {"_id": 1}).limit(1000).to_list(length=1000)
        ids = [str(row["_id"]) for row in matches]
        if tenant_id:
            ids = [tid for tid in ids if tid == tenant_id]
        query["tenant_id"] = {"$in": ids}
    col = support.collection()
    total = await col.count_documents(query)
    rows = await col.find(query, {"samples": 0, "replies": 0, "description": 0}).sort(
        [("last_seen_at", -1), ("_id", -1)]).skip(skip).limit(limit).to_list(length=limit)
    names = {}
    if ctx.is_super_admin and rows:
        tids = list({ObjectId(row["tenant_id"]) for row in rows if ObjectId.is_valid(row["tenant_id"])})
        async for t in Tenant.get_motor_collection().find({"_id": {"$in": tids}}, {"company_name": 1}):
            names[str(t["_id"])] = t.get("company_name", "Company")
    if rows and (ctx.is_super_admin or ctx.role == "company_admin"):
        actor_ids = list({ObjectId(row["actor_id"]) for row in rows if ObjectId.is_valid(row.get("actor_id"))})
        actors = {}
        async for actor in User.get_motor_collection().find({"_id": {"$in": actor_ids}}, {"full_name": 1, "tenant_id": 1}):
            actors[(str(actor["_id"]), actor.get("tenant_id"))] = actor.get("full_name")
        for row in rows:
            row["actor_name"] = actors.get((row.get("actor_id"), row["tenant_id"]))
    return {"items": [view(row, ctx, names) for row in rows], "total": total, "skip": skip, "limit": limit}


@router.get("/tickets/{ticket_id}")
async def ticket_detail(ticket_id: str, ctx: AuthContext = Depends(get_current_user)):
    row = await support.collection().find_one({**scope(ctx), "_id": ticket_id})
    if row and (ctx.is_super_admin or ctx.role == "company_admin") and ObjectId.is_valid(row.get("actor_id")):
        actor = await User.get_motor_collection().find_one({"_id": ObjectId(row["actor_id"]), "tenant_id": row["tenant_id"]}, {"full_name": 1})
        if actor:
            row["actor_name"] = actor.get("full_name")
    return view(row, ctx)


@router.patch("/tickets/{ticket_id}")
async def patch_ticket(ticket_id: str, payload: TicketUpdate, ctx: AuthContext = Depends(get_current_user)):
    if payload.status is not None and not ctx.is_super_admin:
        raise HTTPException(403, "Only platform support can change the issue status.")
    if not payload.status and not payload.reply:
        raise HTTPException(400, "Provide a status or reply.")
    await enforce(f"support-reply:{ctx.user_id}", 30, 600)
    return view(await support.update_ticket({**scope(ctx), "_id": ticket_id}, ctx, payload.status, payload.reply), ctx)

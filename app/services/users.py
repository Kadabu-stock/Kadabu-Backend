# app/services/users.py
"""People management by Admins, with the safeguards from audit C3:

- An Admin cannot change their own roles or remove themselves.
- Granting `owner` needs an Owner's approval.
- A phone change needs an Owner's approval, then takes effect only when the person signs
  in with a code sent to the new number. The old number is told by SMS. (Otherwise an
  Admin could point any PO's or Owner's account at a phone they hold.)
- With email sign-in (SIGNIN_CHANNEL=email, in use) the same holds for email addresses: a
  change needs an Owner's approval, then takes effect only when the person signs in with a code
  sent to the new address; the old address is told by email. Before someone has joined, an
  Admin may fix their address directly (they could not have signed in with it yet). A phone
  change still needs an Owner's approval, and then applies at once (the phone no longer signs in).
- Granting `po` and every change to an Owner's account notify all Owners.
"""

import uuid
from datetime import timedelta

from flask import current_app, g
from sqlalchemy import func, select, update

from ..auth.hashing import hash_secret, new_invite_code
from ..auth.sessions import now, revoke_all_sessions
from ..errors import ApiError
from ..extensions import db
from ..mailer import send_email
from ..models import User, UserChangeRequest, UserRole, Warehouse
from ..sms import send_sms
from .audit import audit
from .notifications import active_users_with_role, notify

WAREHOUSE_ROLES = {"manager", "pos"}


def role_warnings(roles: set[str]) -> list[str]:
    out = []
    if {"po", "manager"} <= roles:
        out.append(
            "Their own stock requests go to another PO, they can't count orders they placed or "
            "recorded, they can't decide mismatches they counted, and they can't spot-check their "
            "own warehouse."
        )
    if {"manager", "pos"} <= roles:
        out.append("The same person receives and sells stock. Spot checks matter more.")
    return out


def get_user(user_id: uuid.UUID, lock: bool = False) -> User:
    q = select(User).where(
        User.id == user_id, User.organisation_id == g.user.organisation_id, User.removed_at.is_(None)
    )
    if lock:
        q = q.with_for_update()
    user = db.session.execute(q).scalar_one_or_none()
    if user is None:
        raise ApiError(404, "NOT_FOUND", "Person not found.")
    return user


def _check_warehouse(roles: set[str], warehouse_id) -> uuid.UUID | None:
    if not roles & WAREHOUSE_ROLES:
        return None
    if warehouse_id is None:
        raise ApiError(
            400,
            "VALIDATION",
            "Choose a warehouse for a Manager or POS Manager.",
            {"fields": [{"field": "warehouseId", "problem": "required"}]},
        )
    wh = db.session.get(Warehouse, warehouse_id)
    if wh is None or wh.archived_at is not None or wh.organisation_id != g.user.organisation_id:
        raise ApiError(
            400,
            "VALIDATION",
            "That warehouse is not active.",
            {"fields": [{"field": "warehouseId", "problem": "inactive"}]},
        )
    return warehouse_id


def _phone_free(phone: str, except_user=None) -> None:
    q = select(User.id).where(User.phone == phone, User.removed_at.is_(None))
    if except_user is not None:
        q = q.where(User.id != except_user)
    if db.session.execute(q).first() is not None:
        raise ApiError(409, "PHONE_TAKEN", "Someone already uses this phone number.")


def email_signin() -> bool:
    return current_app.config.get("SIGNIN_CHANNEL") == "email"


def _email_free(email: str, except_user=None) -> None:
    q = select(User.id).where(User.email == email, User.removed_at.is_(None))
    if except_user is not None:
        q = q.where(User.id != except_user)
    taken = db.session.execute(q).first() is not None
    # Also refuse an address already waiting to become someone else's.
    w = select(UserChangeRequest.id).where(
        UserChangeRequest.kind == "email",
        UserChangeRequest.new_email == email,
        UserChangeRequest.status.in_(("pending", "approved")),
    )
    if except_user is not None:
        w = w.where(UserChangeRequest.user_id != except_user)
    waiting = db.session.execute(w).first()
    if taken or waiting is not None:
        raise ApiError(409, "EMAIL_TAKEN", "Someone already uses this email address.")


def _security_notice(user: User, subject: str, text: str) -> None:
    """Tell the person about a change to their account, on the channel they sign in with."""
    if email_signin():
        if user.email:
            send_email(user.email, subject, text)
    else:
        send_sms(user.phone, "Kadabu: " + text)


def _ensure_one_left(role: str, losing_user_id) -> None:
    """At least one active owner and one active admin, safe against two removals at once (audit M15)."""
    db.session.execute(select(UserRole.user_id).where(UserRole.role == role).with_for_update())
    remaining = db.session.execute(
        select(func.count())
        .select_from(UserRole)
        .join(User, User.id == UserRole.user_id)
        .where(
            UserRole.role == role,
            User.organisation_id == g.user.organisation_id,
            User.removed_at.is_(None),
            User.id != losing_user_id,
        )
    ).scalar_one()
    if remaining == 0:
        label = "Business Owner" if role == "owner" else "Admin"
        raise ApiError(409, "LAST_OF_ROLE", f"There must always be at least one active {label}.")


def _new_invite(user: User) -> str:
    code = new_invite_code()
    user.invite_code_hash = hash_secret(code)
    user.invite_expires = now() + timedelta(days=current_app.config["INVITE_DAYS"])
    return code


def _request_owner_grant(user: User) -> UserChangeRequest:
    req = UserChangeRequest(user_id=user.id, kind="grant_owner", status="pending", requested_by=g.user.id)
    db.session.add(req)
    db.session.flush()
    notify(
        active_users_with_role("owner"),
        "info",
        f"{g.user.name} asked to make {user.name} a Business Owner. Approve or reject.",
        user_change_id=req.id,
        subject_user_id=user.id,
    )
    return req


def create_user(name: str, phone: str, roles: set[str], warehouse_id, email: str | None = None) -> dict:
    if not roles:
        raise ApiError(400, "VALIDATION", "Give at least one role.")
    if email is None and email_signin():
        raise ApiError(
            400,
            "VALIDATION",
            "Enter their email address: they sign in with it.",
            {"fields": [{"field": "email", "problem": "required"}]},
        )
    _phone_free(phone)
    if email is not None:
        _email_free(email)
    wh = _check_warehouse(roles, warehouse_id)
    user = User(name=name, phone=phone, email=email, warehouse_id=wh, created_by=g.user.id)
    granted = roles - {"owner"}
    user.role_rows = [UserRole(role=r) for r in granted]
    code = _new_invite(user)
    db.session.add(user)
    db.session.flush()
    pending = []
    if "owner" in roles:
        pending.append(str(_request_owner_grant(user).id))
    if "po" in granted:
        notify(
            active_users_with_role("owner"),
            "info",
            f"{g.user.name} added {name} as a Procurement Officer.",
            subject_user_id=user.id,
        )
    audit("user.create", "user", user.id, {"roles": sorted(roles), "warehouse_id": str(wh) if wh else None})
    db.session.commit()
    return {"user": user, "inviteCode": code, "warnings": role_warnings(roles), "pendingApprovals": pending}


def update_user(user_id, name=None, phone=None, roles: set[str] | None = None, warehouse_id=..., email=None) -> dict:
    user = get_user(user_id, lock=True)
    is_self = user.id == g.user.id
    target_is_owner = user.has_role("owner")
    end_sessions = False
    pending: list[str] = []
    changes: dict = {}

    if roles is not None and roles != user.roles:
        if is_self:
            raise ApiError(403, "NOT_YOUR_DECISION", "Ask another Admin to change your own roles.")
        if not roles:
            raise ApiError(400, "VALIDATION", "Give at least one role.")
        removed = user.roles - roles
        added = roles - user.roles
        for r in removed & {"owner", "admin"}:
            _ensure_one_left(r, user.id)
        if "admin" in removed:
            user.pin_hash = None
            user.pin_failed = 0
            user.pin_locked_until = None
        if "owner" in added:
            pending.append(str(_request_owner_grant(user).id))
            added = added - {"owner"}
        user.role_rows = [r for r in user.role_rows if r.role not in removed] + [UserRole(role=r) for r in added]
        if removed:
            end_sessions = True
        if "po" in added:
            notify(
                active_users_with_role("owner"),
                "info",
                f"{g.user.name} made {user.name} a Procurement Officer.",
                subject_user_id=user.id,
            )
        changes["roles"] = {"added": sorted(added), "removed": sorted(removed)}

    effective_roles = user.roles
    if warehouse_id is not ... or (roles is not None):
        wanted = user.warehouse_id if warehouse_id is ... else warehouse_id
        new_wh = _check_warehouse(effective_roles, wanted)
        if new_wh != user.warehouse_id:
            user.warehouse_id = new_wh
            end_sessions = True  # audit M8
            changes["warehouse_id"] = str(new_wh) if new_wh else None

    if name is not None and name != user.name:
        changes["name"] = True
        user.name = name

    if phone is not None and phone != user.phone:
        _phone_free(phone, except_user=user.id)
        db.session.execute(
            update(UserChangeRequest)
            .where(
                UserChangeRequest.user_id == user.id,
                UserChangeRequest.kind == "phone",
                UserChangeRequest.status.in_(("pending", "approved")),
            )
            .values(status="cancelled")
        )
        req = UserChangeRequest(
            user_id=user.id,
            kind="phone",
            new_phone=phone,
            status="pending",  # an Owner approves every phone change
            requested_by=g.user.id,
        )
        db.session.add(req)
        db.session.flush()
        pending.append(str(req.id))
        changes["phone"] = "requested"
        notify(
            active_users_with_role("owner"),
            "info",
            f"{g.user.name} asked to change {user.name}'s phone number. Approve or reject.",
            user_change_id=req.id,
            subject_user_id=user.id,
        )

    if email is not None and email != user.email:
        _email_free(email, except_user=user.id)
        db.session.execute(
            update(UserChangeRequest)
            .where(
                UserChangeRequest.user_id == user.id,
                UserChangeRequest.kind == "email",
                UserChangeRequest.status.in_(("pending", "approved")),
            )
            .values(status="cancelled")
        )
        if user.joined_at is None:
            # Not joined yet: nobody has signed in with the old address, so fix it directly.
            user.email = email
            changes["email"] = "changed"
        else:
            req = UserChangeRequest(
                user_id=user.id, kind="email", new_email=email, status="pending", requested_by=g.user.id
            )
            db.session.add(req)
            db.session.flush()
            pending.append(str(req.id))
            changes["email"] = "requested"
            notify(
                active_users_with_role("owner"),
                "info",
                f"{g.user.name} asked to change {user.name}'s email address. Approve or reject.",
                user_change_id=req.id,
                subject_user_id=user.id,
            )

    if target_is_owner and changes:
        notify(
            active_users_with_role("owner"),
            "info",
            f"{g.user.name} edited {user.name}'s account.",
            subject_user_id=user.id,
        )
    if end_sessions:
        revoke_all_sessions(user.id)
    audit("user.update", "user", user.id, changes)
    db.session.commit()
    if changes.get("phone"):
        _security_notice(
            user,
            "Kadabu: phone number change requested",
            "Someone asked to change the phone number on your account. "
            "If this wasn't you, tell the Business Owner now.",
        )
    if changes.get("email") == "requested":
        _security_notice(
            user,
            "Kadabu: email address change requested",
            "Someone asked to change the email address you sign in with. "
            "If this wasn't you, tell the Business Owner now.",
        )
    return {"user": user, "warnings": role_warnings(user.roles), "pendingApprovals": pending}


def remove_user(user_id) -> None:
    user = get_user(user_id, lock=True)
    if user.id == g.user.id:
        raise ApiError(403, "NOT_YOUR_DECISION", "You can't remove yourself.")
    for r in user.roles & {"owner", "admin"}:
        _ensure_one_left(r, user.id)
    user.removed_at = now()
    revoke_all_sessions(user.id)
    db.session.execute(
        update(UserChangeRequest)
        .where(UserChangeRequest.user_id == user.id, UserChangeRequest.status.in_(("pending", "approved")))
        .values(status="cancelled")
    )
    if "owner" in user.roles or "po" in user.roles:
        notify(active_users_with_role("owner"), "info", f"{g.user.name} removed {user.name}.", subject_user_id=user.id)
    audit("user.remove", "user", user.id)
    db.session.commit()


def new_invite_code_for(user_id) -> str:
    user = get_user(user_id, lock=True)
    if user.joined_at is not None:
        raise ApiError(409, "ALREADY_JOINED", "This person has already joined.")
    code = _new_invite(user)
    audit("user.invite_code", "user", user.id)
    db.session.commit()
    return code


def decide_change(request_id, approve: bool) -> UserChangeRequest:
    """Owner approves or rejects a pending owner grant, phone change or email change."""
    req = db.session.execute(
        select(UserChangeRequest).where(UserChangeRequest.id == request_id).with_for_update()
    ).scalar_one_or_none()
    if req is None:
        raise ApiError(404, "NOT_FOUND", "Request not found.")
    if req.status != "pending":
        raise ApiError(409, "STALE_STATE", "This request was already decided.")
    if req.requested_by == g.user.id:
        raise ApiError(403, "NOT_YOUR_DECISION", "Someone else must approve a change you asked for.")
    if req.kind == "grant_owner" and req.user_id == g.user.id:
        raise ApiError(403, "NOT_YOUR_DECISION", "You can't approve your own promotion.")
    target = get_user(req.user_id, lock=True)
    req.decided_by = g.user.id
    req.decided_at = now()
    if not approve:
        req.status = "rejected"
    elif req.kind == "grant_owner":
        if "owner" not in target.roles:
            target.role_rows.append(UserRole(role="owner"))
        req.status = "applied"
        req.applied_at = now()
    elif req.kind == "phone" and email_signin():
        # The phone no longer signs anyone in, so there is nothing to prove: apply it now.
        _phone_free(req.new_phone, except_user=target.id)
        target.phone = req.new_phone
        req.status = "applied"
        req.applied_at = now()
    else:
        req.status = "approved"  # takes effect when they sign in with a code sent to the new number / address
    requester = db.session.get(User, req.requested_by)
    notify(
        [requester] if requester else [],
        "info",
        f"{g.user.name} {'approved' if approve else 'rejected'} the change for {target.name}.",
        user_change_id=req.id,
        subject_user_id=target.id,
    )
    audit(f"user_change.{'approve' if approve else 'reject'}", "user_change", req.id, {"kind": req.kind})
    db.session.commit()
    return req


def user_out(user: User) -> dict:
    return {
        "id": str(user.id),
        "name": user.name,
        "phone": user.phone,
        "email": user.email,
        "roles": sorted(user.roles),
        "warehouseId": str(user.warehouse_id) if user.warehouse_id else None,
        "joined": user.joined_at is not None,
        "joinedAt": user.joined_at.isoformat() if user.joined_at else None,
        "hasPin": user.pin_hash is not None,
    }

# app/cli.py
from datetime import UTC, datetime, timedelta

import click
from flask import current_app

from .auth.hashing import hash_secret
from .extensions import db
from .mailer import normalise_email
from .models import Driver, ExpenseType, Product, User, UserRole, Warehouse
from .phones import normalise_phone


def register_cli(app) -> None:
    @app.cli.command("seed")
    def seed():
        """Load demo data. Development and test only (audit C5)."""
        if not current_app.extensions["kadabu_config"].dev_shortcuts_allowed:
            raise click.ClickException("flask seed only runs when APP_ENV is development or test.")
        if db.session.query(User.id).first() is not None:
            raise click.ClickException("The database already has users; seed only runs on an empty database.")
        load_seed()
        click.echo("Seed data loaded.")

    @app.cli.command("create-admin")
    @click.argument("name")
    @click.argument("phone")
    @click.argument("email", required=False)
    def create_admin(name: str, phone: str, email: str | None):
        """Add the first Admin on a new database. They set their PIN at their first Admin sign-in.

        flask create-admin "Full Name" "0803 000 0000" admin@example.com
        """
        if db.session.query(UserRole.user_id).filter(UserRole.role == "admin").first() is not None:
            raise click.ClickException("An Admin already exists. Add more people from the app.")
        try:
            number = normalise_phone(phone)
        except Exception as e:  # noqa: BLE001
            raise click.ClickException(f"Phone number not recognised: {e}") from e
        address = _email_arg(email)
        if db.session.query(User.id).filter(User.phone == number).first() is not None:
            raise click.ClickException("Someone already uses this phone number.")
        if address and db.session.query(User.id).filter(User.email == address).first() is not None:
            raise click.ClickException("Someone already uses this email address.")
        u = User(name=name.strip(), phone=number, email=address, joined_at=datetime.now(UTC))
        u.role_rows = [UserRole(role="admin")]
        db.session.add(u)
        db.session.commit()
        click.echo(f"Admin {u.name} added. Sign in with Admin sign-in: leave the PIN empty the first time.")

    @app.cli.command("set-email")
    @click.argument("phone")
    @click.argument("email")
    def set_email(phone: str, email: str):
        """Give an email address to someone added before email sign-in (only if they have none).

        flask set-email "0803 000 0000" person@example.com
        To change an address someone already has, an Admin edits them in the app (Owner approves).
        """
        try:
            number = normalise_phone(phone)
        except Exception as e:  # noqa: BLE001
            raise click.ClickException(f"Phone number not recognised: {e}") from e
        address = _email_arg(email)
        u = db.session.query(User).filter(User.phone == number, User.removed_at.is_(None)).one_or_none()
        if u is None:
            raise click.ClickException("Nobody active has that phone number.")
        if u.email:
            raise click.ClickException("They already have an email address. Change it from the app instead.")
        if db.session.query(User.id).filter(User.email == address, User.removed_at.is_(None)).first() is not None:
            raise click.ClickException("Someone already uses this email address.")
        u.email = address
        db.session.commit()
        click.echo(f"{u.name} now signs in with {address}.")

    @app.cli.command("make-owner")
    @click.argument("email")
    def make_owner(email: str):
        """Make someone a Business Owner from the server (for example the first Owner on a new database).

        flask make-owner owner@example.com
        In the app, an Admin can only ask for the Owner role; an existing Owner must approve it.
        """
        from .models import UserChangeRequest
        from .services.audit import audit

        address = normalise_email(email)
        u = db.session.query(User).filter(User.email == address, User.removed_at.is_(None)).one_or_none()
        if u is None:
            raise click.ClickException(f"Nobody active has {address}.")
        if u.has_role("owner"):
            raise click.ClickException(f"{u.name} is already a Business Owner.")
        u.role_rows.append(UserRole(role="owner"))
        t = datetime.now(UTC)
        pending = db.session.query(UserChangeRequest).filter(
            UserChangeRequest.user_id == u.id,
            UserChangeRequest.kind == "grant_owner",
            UserChangeRequest.status == "pending",
        )
        for req in pending:
            req.status, req.decided_at, req.applied_at = "applied", t, t
        audit("user.owner.granted_from_server", "user", u.id)
        db.session.commit()
        click.echo(f"{u.name} is now a Business Owner and can sign in normally.")

    @app.cli.command("email-check")
    @click.argument("email")
    @click.option("--send", is_flag=True, help="Also send a test email to this address, right now.")
    def email_check(email: str, send: bool):
        """Find out why a sign-in email doesn't arrive.

        flask email-check you@example.com --send
        """
        cfg = current_app.config
        address = normalise_email(email)
        key = cfg.get("RESEND_API_KEY") or ""
        click.echo(f"SIGNIN_CHANNEL = {cfg.get('SIGNIN_CHANNEL')}   (must be email)")
        click.echo(f"EMAIL_PROVIDER = {cfg.get('EMAIL_PROVIDER')}   (must be resend to really send)")
        click.echo(f"EMAIL_FROM     = {cfg.get('EMAIL_FROM')}")
        click.echo(f"RESEND_API_KEY = {(key[:6] + '...') if key else '(empty)'}")
        if cfg.get("REDIS_URL"):
            click.echo("REDIS_URL is set: emails go to a queue and only `rq worker email` sends them.")
            click.echo("  On your own computer, leave REDIS_URL empty so emails are sent straight away.")

        u = db.session.query(User).filter(User.email == address, User.removed_at.is_(None)).one_or_none()
        now = datetime.now(UTC)
        if u is None:
            click.echo(f"Account: nobody active has {address}. Sign-in and invite send nothing for it.")
        elif not u.roles:
            click.echo(f"Account: {u.name} has no role yet (a Business Owner role waits for an Owner's approval).")
            click.echo(f"  Give it from the server with: flask make-owner {address}")
        elif u.joined_at is not None:
            click.echo(f"Account: {u.name} has joined. Use normal sign-in (not the invite screen).")
        elif u.invite_expires is None or u.invite_expires <= now:
            click.echo(f"Account: {u.name} hasn't joined and their invite has expired. Make a new invite code.")
        else:
            click.echo(f"Account: {u.name} hasn't joined. Use the invite screen with their invite code.")

        if send:
            from .mailer import EmailNotSent, deliver

            try:
                deliver(address, "Kadabu test email", "This is a test email from your Kadabu server.", dict(cfg))
            except EmailNotSent as e:
                raise click.ClickException(f"Not sent. {e}. The warning line above gives Resend's reason.") from e
            if cfg.get("EMAIL_PROVIDER") == "resend":
                click.echo("Resend accepted the test email. Check the inbox and spam, and Resend's Emails page.")

    from .services.stock_cli import register_stock_cli

    register_stock_cli(app)


def _email_arg(email: str | None) -> str | None:
    if current_app.config.get("SIGNIN_CHANNEL") == "email" and not email:
        raise click.ClickException("Give an email address: people sign in with it.")
    if not email:
        return None
    try:
        return normalise_email(email)
    except Exception as e:  # noqa: BLE001
        raise click.ClickException(f"Email address not recognised: {e}") from e


def seed_email(name: str) -> str:
    """Demo people sign in with <first name>@kadabu.test: umar@, musa@, hauwa@, fatima@ ..."""
    first = name.removeprefix("Alhaji ").split()[0]
    return f"{first.lower()}@kadabu.test"


SEED_PEOPLE = [
    ("Alhaji Umar Bello", "0803 000 1002", ["owner"], None),
    ("Musa Abdullahi", "0803 000 1003", ["admin", "po"], None),
    ("Abdullahi Garba", "0803 000 1012", ["po"], None),
    ("Hauwa Bukar", "0803 000 1006", ["manager"], "Maiduguri"),
    ("Babagana Modu", "0803 000 1008", ["manager"], "Maiduguri"),
    ("Sani Danjuma", "0803 000 1007", ["manager"], "Kaduna"),
    ("Fatima Garba", "0803 000 1009", ["manager"], "Kaduna"),  # not yet joined, invite KD7Q2M
    ("Aisha Lawan", "0803 000 1010", ["pos"], "Maiduguri"),
    ("Grace Audu", "0803 000 1011", ["pos"], "Kaduna"),
]
SEED_PRODUCTS = [
    ("Malt drink 33cl · 24-pack", 12_500),
    ("Soft drink 35cl · 12-pack", 6_800),
    ("Energy drink 50cl · 24-pack", 14_000),
    ("Bottled water 75cl · 12-pack", 3_200),
]


def load_seed() -> dict:
    now = datetime.now(UTC)
    whs = {
        "Maiduguri": Warehouse(name="Maiduguri Warehouse", state="Borno", city="Maiduguri"),
        "Kaduna": Warehouse(name="Kaduna Warehouse", state="Kaduna", city="Kaduna"),
    }
    db.session.add_all(whs.values())
    db.session.flush()
    users = {}
    for name, phone, roles, wh in SEED_PEOPLE:
        email = seed_email(name)
        u = User(name=name, phone=normalise_phone(phone), email=email, warehouse_id=whs[wh].id if wh else None)
        if name == "Fatima Garba":
            u.invite_code_hash = hash_secret("KD7Q2M")
            u.invite_expires = now + timedelta(days=7)
        else:
            u.joined_at = now
        if "admin" in roles:
            u.pin_hash = hash_secret("1234")
        u.role_rows = [UserRole(role=r) for r in roles]
        db.session.add(u)
        users[name] = u
    for name, price in SEED_PRODUCTS:
        db.session.add(Product(name=name, price_naira=price))
    for name in ["Fuel", "Loading", "Tolls", "Offloading"]:  # drivers are paid outside the app
        db.session.add(ExpenseType(name=name))
    db.session.add(Driver(name="Yusuf Bello", phone=normalise_phone("0803 000 1005")))
    db.session.add(Driver(name="Ibrahim Musa", phone=normalise_phone("0803 000 1013")))
    db.session.commit()
    return {"warehouses": whs, "users": users}

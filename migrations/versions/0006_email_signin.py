"""Email sign-in through SendGrid: people sign in with a 6-digit code sent to their email.

Non-destructive. Nothing is dropped; existing rows keep working.
- users.email (new, nullable): lower-case, unique among active people. People added before this
  change have none until an Admin (or `flask set-email`) gives them one.
- otp_codes.email (new, nullable) and otp_codes.phone becomes nullable: a code belongs to a phone
  (SMS / WhatsApp) or to an email address, exactly one of the two.
- otp purpose 'email_change': the first sign-in with a newly approved address.
- user_change_requests.new_email (new, nullable) and kind 'email': an email change an Owner approves.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("email", sa.Text(), nullable=True))
    op.create_index(
        "users_email_active",
        "users",
        ["email"],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL AND email IS NOT NULL"),
    )

    op.add_column("otp_codes", sa.Column("email", sa.Text(), nullable=True))
    op.alter_column("otp_codes", "phone", existing_type=sa.Text(), nullable=True)
    op.create_check_constraint("otp_phone_or_email", "otp_codes", "(phone IS NULL) <> (email IS NULL)")
    op.drop_constraint("otp_purpose", "otp_codes", type_="check")
    op.create_check_constraint(
        "otp_purpose", "otp_codes", "purpose IN ('signin','admin','admin_setup','invite','phone_change','email_change')"
    )
    op.create_index("otp_codes_email", "otp_codes", ["email", "created_at"])

    op.add_column("user_change_requests", sa.Column("new_email", sa.Text(), nullable=True))
    op.drop_constraint("ucr_kind", "user_change_requests", type_="check")
    op.create_check_constraint("ucr_kind", "user_change_requests", "kind IN ('phone','grant_owner','email')")
    op.create_check_constraint(
        "ucr_email_needs_address", "user_change_requests", "kind <> 'email' OR new_email IS NOT NULL"
    )
    op.create_index(
        "ucr_new_email_open", "user_change_requests", ["new_email"], postgresql_where=sa.text("status = 'approved'")
    )


def downgrade():
    op.drop_index("ucr_new_email_open", table_name="user_change_requests")
    op.drop_constraint("ucr_email_needs_address", "user_change_requests", type_="check")
    op.execute(
        "UPDATE notifications SET user_change_id = NULL "
        "WHERE user_change_id IN (SELECT id FROM user_change_requests WHERE kind = 'email')"
    )
    op.execute("DELETE FROM user_change_requests WHERE kind = 'email'")
    op.drop_constraint("ucr_kind", "user_change_requests", type_="check")
    op.create_check_constraint("ucr_kind", "user_change_requests", "kind IN ('phone','grant_owner')")
    op.drop_column("user_change_requests", "new_email")

    op.drop_index("otp_codes_email", table_name="otp_codes")
    op.execute("DELETE FROM otp_codes WHERE email IS NOT NULL")
    op.drop_constraint("otp_purpose", "otp_codes", type_="check")
    op.create_check_constraint(
        "otp_purpose", "otp_codes", "purpose IN ('signin','admin','admin_setup','invite','phone_change')"
    )
    op.drop_constraint("otp_phone_or_email", "otp_codes", type_="check")
    op.alter_column("otp_codes", "phone", existing_type=sa.Text(), nullable=False)
    op.drop_column("otp_codes", "email")

    op.drop_index("users_email_active", table_name="users")
    op.drop_column("users", "email")

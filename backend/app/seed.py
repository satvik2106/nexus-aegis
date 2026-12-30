"""Create a demo organization with one user per role. Passwords are generated, never built in.

Usage: python -m app.seed
"""

import asyncio
import os
import secrets

from sqlalchemy import select

from app.core.db import get_engine, get_sessionmaker
from app.core.security import hash_password
from app.models import Membership, Organization, User
from app.services.identity import audit

ROLES = ["owner", "admin", "engineer", "analyst", "viewer"]


async def main() -> None:
    password = os.environ.get("NEXUS_SEED_PASSWORD") or f"{secrets.token_urlsafe(12)}7a"
    async with get_sessionmaker()() as session:
        if await session.scalar(select(Organization.id).where(Organization.slug == "demo")):
            print("Demo organization already exists; nothing changed.")
        else:
            org = Organization(name="Demo Operations", slug="demo")
            session.add(org)
            await session.flush()
            for role in ROLES:
                user = User(email=f"{role}@demo.example.com", full_name=f"Demo {role.title()}",
                            password_hash=hash_password(password))
                session.add(user)
                await session.flush()
                session.add(Membership(organization_id=org.id, user_id=user.id, role=role))
            await audit(session, org.id, None, "organization.seeded")
            await session.commit()
            print(f"Seeded users: {', '.join(r + '@demo.example.com' for r in ROLES)}")
            print(f"Password (shown once): {password}")
    await get_engine().dispose()


asyncio.run(main())

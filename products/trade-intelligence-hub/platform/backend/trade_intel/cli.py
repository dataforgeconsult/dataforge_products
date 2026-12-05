"""Command line: `tih api | worker | init-db | create-admin | seed-demo`."""
from __future__ import annotations

import argparse
import getpass
import os
import sys


def main(argv=None):
    p = argparse.ArgumentParser(prog="tih", description="Trade Intelligence Hub")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("api", help="run the web app + API")
    a.add_argument("--host", default=os.environ.get("TIH_HOST", "0.0.0.0"))
    a.add_argument("--port", type=int, default=int(os.environ.get("TIH_PORT", "8092")))
    a.add_argument("--workers", type=int, default=int(os.environ.get("TIH_WEB_CONCURRENCY", "2")))
    sub.add_parser("worker", help="run the scheduler / background worker")
    sub.add_parser("init-db", help="create tables")
    ca = sub.add_parser("create-admin", help="create a DataForge staff (super admin) account")
    ca.add_argument("email")
    ca.add_argument("--name", default="DataForge Admin")
    sd = sub.add_parser("seed-demo", help="create a demo organisation with every solution and sample data")
    sd.add_argument("--email", default="demo@tradehub.example")
    sd.add_argument("--password", default="Demo-Password-2026!")
    args = p.parse_args(argv)

    if args.cmd == "api":
        import uvicorn

        uvicorn.run("trade_intel.app:app", host=args.host, port=args.port, workers=args.workers, proxy_headers=True, forwarded_allow_ips="*")
    elif args.cmd == "worker":
        from .worker import run

        run()
    elif args.cmd == "init-db":
        from .db import init_db

        init_db()
        print("tables ready")
    elif args.cmd == "create-admin":
        from sqlalchemy import func, select

        from .db import User, init_db, session_scope
        from .security import hash_password, password_problems

        init_db()
        pw = os.environ.get("TIH_ADMIN_PASSWORD") or getpass.getpass("Password: ")
        probs = password_problems(pw, args.email)
        if probs:
            sys.exit("Password needs " + "; ".join(probs))
        with session_scope() as s:
            u = s.execute(select(User).where(func.lower(User.email) == args.email.lower())).scalar_one_or_none()
            if u is None:
                u = User(email=args.email.lower(), name=args.name, email_verified=True)
                s.add(u)
            u.password_hash, u.is_superadmin = hash_password(pw), True
        print(f"super admin {args.email} ready")
    elif args.cmd == "seed-demo":
        from datetime import timedelta

        from sqlalchemy import func, select

        from .db import Membership, Org, User, init_db, session_scope, utcnow
        from .plans import MODULE_IDS
        from .security import hash_password
        from .seed import seed_org

        init_db()
        with session_scope() as s:
            u = s.execute(select(User).where(func.lower(User.email) == args.email.lower())).scalar_one_or_none()
            if u is None:
                u = User(email=args.email.lower(), name="Demo User", password_hash=hash_password(args.password), email_verified=True)
                s.add(u)
                s.flush()
            o = Org(name="Sahel Consumer Goods (demo)", slug=f"demo-{utcnow():%m%d%H%M%S}", plan="global", modules=list(MODULE_IDS), status="active",
                    onboarding={"profile": True, "modules": True, "team": True, "data": True, "api": True, "complete": True})
            s.add(o)
            s.flush()
            s.add(Membership(org_id=o.id, user_id=u.id, role="owner"))
            oid, o_slug = o.id, o.slug
        print(seed_org(oid, list(MODULE_IDS)))
        agent_email = "agent@tradehub.example"
        with session_scope() as s:
            au = s.execute(select(User).where(func.lower(User.email) == agent_email)).scalar_one_or_none()
            if au is None:
                au = User(email=agent_email, name="Tunde Bakare", password_hash=hash_password(args.password), email_verified=True)
                s.add(au)
                s.flush()
            s.add(Membership(org_id=oid, user_id=au.id, role="agent"))
        print(f"field agent login: {agent_email} / {args.password} (agent AG-001)")
        print(f"workspace: {o_slug}  (field app: /field, shopper code check: /verify/{o_slug})")
        print(f"demo org ready: sign in as {args.email} / {args.password}")


if __name__ == "__main__":
    main()

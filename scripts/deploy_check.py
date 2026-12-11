#!/usr/bin/env python3
"""Pre-flight deployment readiness checker for ATLAS."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.config.settings import settings


def main() -> int:
    print("=" * 64)
    print("  ATLAS DEPLOYMENT PRE-FLIGHT CHECK")
    print("=" * 64)
    print(f"Environment:       {settings.environment}")
    print(f"LLM Provider:      {settings.llm_provider} ({settings.gemini_model})")
    print(f"CORS Origins:      {settings.cors_allow_origins}")

    warnings: list[str] = []
    failures: list[str] = []

    if settings.llm_provider.lower() == "gemini" and not settings.gemini_api_key:
        msg = "GEMINI_API_KEY is not configured for gemini provider."
        if settings.environment.lower() == "production":
            failures.append(msg)
        else:
            warnings.append(msg)

    if settings.environment.lower() == "production":
        if not settings.supabase_url:
            failures.append("SUPABASE_URL must be set in production mode.")
        if not settings.database_url:
            failures.append("DATABASE_URL must be set for persistent production storage.")
        if settings.debug:
            warnings.append("DEBUG=true is enabled while ENVIRONMENT=production.")
        if not settings.enable_hsts:
            warnings.append("ENABLE_HSTS=false; enable behind HTTPS termination.")

    if settings.database_url:
        try:
            import psycopg

            with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public' AND table_name LIKE 'atlas_%';"
                ).fetchone()
                table_count = int(row[0]) if row else 0
                print(f"PostgreSQL Check:  OK ({table_count} atlas_* tables in public schema)")
                if table_count < 8:
                    warnings.append(
                        f"Expected 8 atlas_* tables in public schema, found {table_count}. Run scripts/apply_migrations.py."
                    )
        except Exception as exc:
            failures.append(f"Database connectivity check failed: {exc}")
    else:
        print("PostgreSQL Check:  Skipped (DATABASE_URL not set; using in-memory mode)")

    if warnings:
        print("\nWarnings:")
        for w in warnings:
            print(f"  [!] {w}")

    if failures:
        print("\nFailures:")
        for f in failures:
            print(f"  [X] {f}")
        print("\nPre-flight status: FAILED")
        return 1

    print("\nPre-flight status: READY FOR DEPLOYMENT")
    return 0


if __name__ == "__main__":
    sys.exit(main())

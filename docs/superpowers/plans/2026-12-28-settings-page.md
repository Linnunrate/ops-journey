# Settings Page Implementation Plan

> **For agentic workers:** Execute inline, task by task. Write each test first, run it, watch it fail for the missing behavior, then implement minimally and rerun.

**Goal:** Ship an admin-only settings page with user management, read-only system status, and audited mutations.

**Architecture:** Add a user-management service that owns validation, password hashing, atomic audit writes, and admin invariants. Both API and server-rendered web routes call it. Add a separate settings web router/templates; reuse the existing base layout and CSS.

**Tech Stack:** FastAPI, SQLAlchemy 2, Pydantic v2, Jinja2, MySQL/PyMySQL, Alembic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-28-settings-page-design.md`

## Global Constraints

- No new tables or migration; use existing `users` and `audit_logs`.
- No password, hash, JWT secret, database URL, or webhook URL in templates, API responses, or audit details.
- Admin-only for all settings pages and user-writing APIs; authenticated non-admins get 403.
- API and HTML share service behavior; successful user mutations are audited exactly once.
- Preserve existing assets, metrics, inspection, alerts, audit, and asset APIs.
- Tests use the real MySQL `ops_test` database; never point tests at production `ops`.

## File Map

- `app/schemas/auth.py`: add partial user update and password reset payloads.
- `app/services/user_service.py`: new service for list/create/update/reset and invariants.
- `app/api/v1/auth.py`: delegate create, add PATCH and reset-password routes.
- `app/web/settings_routes.py`: admin pages, forms, and read-only status.
- `app/templates/settings.html`, `settings_user_form.html`, `settings_password_form.html`: new pages.
- `app/templates/base.html`, `app/static/app.css`: admin-only nav link and minimal styles.
- `app/main.py`: include settings router.
- `app/services/audit_service.py`, `app/core/audit_middleware.py`: new labels; avoid duplicate API audit.
- `tests/test_user_service.py`, `tests/test_user_api.py`, `tests/test_settings_ui.py`: new coverage.

## Interfaces

```python
class UserManagementError(Exception):
    message: str
    status_code: int  # 404 or 409

def create_user(db: Session, payload: UserCreate, *, actor: User, ip: str | None = None) -> User
def update_user(db: Session, user_id: int, payload: UserUpdate, *, actor: User, ip: str | None = None) -> User
def reset_password(db: Session, user_id: int, payload: UserPasswordReset, *, actor: User, ip: str | None = None) -> User
```

API:

- `PATCH /api/v1/auth/users/{user_id}` body `UserUpdate`, returns `UserOut`.
- `POST /api/v1/auth/users/{user_id}/reset-password` body `UserPasswordReset`, returns 204.
- Existing `POST /api/v1/auth/users` retains its request/response contract.

Web routes:

- `GET /settings`
- `GET|POST /settings/users/new`
- `GET|POST /settings/users/{user_id}/reset-password`
- `POST /settings/users/{user_id}/role`
- `POST /settings/users/{user_id}/toggle`

## Task 1: Service layer and schemas

**Files:** `app/schemas/auth.py`, `app/services/user_service.py`, `tests/test_user_service.py`.

**Steps:**

1. Add failing service tests covering:
   - create stores a password hash, defaults/target role, and writes `user.create` without a password;
   - duplicate username raises `UserManagementError` with status 409 and adds no user/audit;
   - partial role and activation changes write one `user.update` audit entry with before/after details;
   - missing user raises 404;
   - admin cannot disable or demote self (409, state unchanged);
   - the defensive last-active-admin guard rejects removing the final active admin (409);
   - reset changes the hash and writes `user.password_reset` without password/hash.
2. Add `Password` constraints via `UserPasswordReset` and `UserUpdate` with at least one field.
3. Implement service methods. Lock active admin rows then the target row with `SELECT … FOR UPDATE` inside update/reset transaction paths; reject violations before mutation; call `record_audit(..., commit=False)` and commit once. Hash via existing `hash_password`. Map raw duplicate-key `IntegrityError` to 409.
4. Run service tests RED then GREEN, run the full suite, commit.

## Task 2: User management API

**Files:** `app/api/v1/auth.py`, `app/core/audit_middleware.py`, `tests/test_user_api.py`, `tests/test_audit.py`.

**Steps:**

1. Add failing API tests for auth (401), role (403), list/create compatibility, PATCH role/active, 422 empty body, 404, 409 self-protection, login and existing-token behavior after deactivate, password reset old/new login and 204 response, and exactly one audit event per successful mutation.
2. Refactor POST create to `user_service.create_user` using the authenticated admin and `client_ip(request)`.
3. Add PATCH and reset endpoints, translating `UserManagementError.status_code` to HTTP detail.
4. Remove the user POST rule from middleware so service audit is the single source.
5. Run API + audit tests RED then GREEN; full suite; commit.

## Task 3: Settings UI

**Files:** `app/web/settings_routes.py`, new templates, `base.html`, `app.css`, `app/main.py`, `tests/test_settings_ui.py`.

**Steps:**

1. Add failing UI tests for unauthenticated redirect, viewer/operator 403 and hidden nav link, admin nav link and page content, version/scheduler/session/channel statuses without secrets, create success/validation/duplicate, role update, other-user toggle, self-protection, reset password mismatch/success, non-admin POST 403 with no mutation, missing-user 404, and audit rows.
2. Add router helpers and pages. Show only booleans and safe status values. Use allowlisted success messages and 303 redirects. Do not prefill password fields or expose raw exceptions.
3. Hide the settings nav item from non-admins; remove the inert placeholder for admins by linking to `/settings`.
4. Use existing design tokens/components; add only compact styles for role controls and the status card.
5. Run UI tests RED then GREEN; full suite; commit.

## Task 4: Integration verification and delivery

**Steps:**

1. Add audit label mapping for `user.update` and `user.password_reset`; verify audit log page renders new actions.
2. Run `ruff check app tests`, full `pytest -q`, and `git diff --check`; read full results and fix any failures with RED→GREEN tests.
3. Perform a fresh-context review if subagent tooling is available; otherwise perform a separate self-review against the spec and record it in the ledger.
4. Commit, push the feature branch, integrate into remote deploy ref according to repository practice, rebuild the app image, load it into the kind nodes (offline workaround if needed), restart deployment, and wait for rollout.
5. Verify live UI/API with admin and read-only credentials, check audit increase, application logs, and health. Remove temporary test users created solely for the demo check if they are not part of a sensible demo dataset; do not leave test passwords or temporary config behind.

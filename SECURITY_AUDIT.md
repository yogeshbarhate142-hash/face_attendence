# Yog Attendance — Security Audit

**Review date:** 2026-12-26  
**Scope:** Static review of the Flask backend, browser JavaScript, HTML templates, dependency manifest and existing smoke tests on `main`.  
**Branch:** `security/audit-2026-12`

> This is a code-review assessment, not a penetration test. Findings describe risks visible in the reviewed source and should be validated in a controlled test environment.

## Executive summary

The project has useful foundations: parameterized SQL queries, password hashing, organization-scoped admin queries, HTTP-only session cookies, upload-size limits, and cleanup of temporary kiosk images. It is not production-ready for biometric attendance yet.

## Findings

| ID | Severity | Area | Finding | Recommended remediation |
|---|---|---|---|---|
| YA-01 | High | Kiosk API | `POST /api/kiosk/identify` is unauthenticated and has no rate limiting. It performs face comparisons against every enrolled member, enabling expensive request abuse and attendance manipulation attempts. | Add a dedicated, bounded abuse-control strategy for kiosk requests; enforce request timeouts and concurrency limits; monitor abuse. Keep public kiosk operation intentional and documented. |
| YA-02 | High | Biometric assurance | `DeepFace.verify(... anti_spoofing=False)` is used. Face matching alone does not establish that a live person is present. | Do not treat recognition as liveness. Add and validate a presentation-attack detection flow before relying on biometric attendance; retain a manual alternative. |
| YA-03 | High | Password recovery | `/api/admin/reset-password` uses a shared static `ADMIN_RESET_KEY`. There is no per-account recovery proof, expiry, one-time token, or rate limit. | Disable this route until a proper verified-email recovery flow exists, or protect it as a tightly controlled operator-only break-glass process with strong secret management, rotation, audit, and rate limiting. |
| YA-04 | High | CSRF | Cookie-authenticated state-changing admin endpoints do not use CSRF tokens. `SameSite=Lax` is helpful but should not be the only CSRF defense. | Add CSRF tokens to signup/login/logout and all admin mutations; validate Origin/Referer as defense in depth. |
| YA-05 | High | Privacy / retention | Enrolled face images are stored on disk without a member deletion workflow, retention policy, or documented backup/deletion handling. | Implement member offboarding and biometric deletion, retention rules, access restrictions, encrypted storage/backups, and a clear privacy notice/consent record. |
| YA-06 | Medium | Session security | `SESSION_COOKIE_SECURE` defaults to false and the app generates a new secret at startup if `FLASK_SECRET_KEY` is missing. | Fail closed in production when secrets are missing; require a stable high-entropy secret; set Secure cookies behind HTTPS and configure trusted proxy handling correctly. |
| YA-07 | Medium | Upload validation | `save_image` trusts the client-provided MIME type and filename presence. The image is not explicitly decoded and normalized under pixel/dimension limits before storage and model processing. | Validate actual file signatures, decode with a safe image library, cap dimensions/pixels, re-encode to a known format, and use generated filenames. |
| YA-08 | Medium | Rate limiting | Existing `ATTENDANCE_ATTEMPTS` is process-local, unbounded by client cardinality, and only used by `/api/attendance`. It does not protect kiosk, signup, login, or reset. | Use a shared store such as Redis or a gateway-level limiter; apply endpoint-specific limits and bounded memory behavior. |
| YA-09 | Medium | Attendance integrity | Kiosk check-in/check-out state is read and then inserted without an explicit per-member/day transaction lock or uniqueness constraint. Concurrent kiosk requests can race. | Make attendance transitions atomic and enforce a database invariant/idempotency key so concurrent requests cannot create duplicate or invalid transitions. |
| YA-10 | Medium | Database lifecycle | The `connect()` helper returns SQLite connections used with `with connect()`. The sqlite3 context manager commits/rolls back but does not itself close the connection. | Use a connection-closing context manager or explicit `finally: close()`; add tests for repeated requests and resource cleanup. |
| YA-11 | Medium | Security headers | No application-wide security-header policy is visible in the reviewed Flask code. | Add HSTS (HTTPS only), CSP, X-Content-Type-Options, Referrer-Policy, and an appropriate Permissions-Policy; test the policy against camera access and assets. |
| YA-12 | Low | Dependency hygiene | `requirements.txt` uses broad lower bounds and has no lock/constraints file. | Pin and regularly update tested dependencies; add dependency and secret scanning in CI. |

## Positive controls observed

- Passwords are stored using Werkzeug password hashing rather than plaintext.
- SQL statements use bound parameters.
- Admin report and member-enrollment endpoints check the admin session.
- Session cookies are HTTP-only and use SameSite=Lax.
- Upload request size is capped at 5 MiB.
- Temporary kiosk images are removed in a `finally` block.
- Admin report queries are scoped to the current organization.

## Recommended remediation order

1. Disable or strongly restrict the static-key password reset endpoint.
2. Add CSRF protection and production-safe session configuration.
3. Add shared rate limits and request/concurrency controls to kiosk, login, signup, and recovery endpoints.
4. Make attendance transitions atomic and idempotent.
5. Harden image decoding and resource limits.
6. Implement biometric consent, retention, deletion, and access controls.
7. Add tested liveness / presentation-attack detection before production use.
8. Add security headers, dependency pinning, and automated security tests.

## Production release gate

Do not deploy this as a consequential biometric attendance system until the high-severity findings are remediated, biometric privacy controls are implemented, liveness performance is independently tested, and a security review has been completed. Maintain a non-biometric attendance alternative.

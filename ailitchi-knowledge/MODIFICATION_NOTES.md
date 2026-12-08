# Pilot UI/ACL modification notes

## Implemented
- Chat: show the submitted question immediately while the answer is loading.
- Chat: add multi-select document scope and send existing `document_ids` to `/chat/completions`.
- Knowledge bases: add delete action using the existing soft-delete API; make visibility labels human-readable.
- Knowledge base creation: replace unsupported frontend `internal` value with backend-supported `tenant_public`.
- Documents: add delete action using the existing soft-delete API.
- Documents: merge “create document + first version upload” into one UI flow; default title from filename; description optional.
- Users: add soft-delete/disable employee endpoint and UI action; prevent deleting self or a superuser.
- Users: add effective resource-access view (knowledge-base-level or document-level).
- Current account: show effective resource retrieval access.
- Navigation/routes: non-superusers only see Chat and Current Account; admin pages are guarded in the frontend.
- Retrieval discovery: authenticated non-admin users can list only knowledge bases/documents for which their ACL retrieval scope is non-empty. This closes the “document grant exists but parent KB is not selectable” gap.

## Important backend findings
- `document_ids` was already supported by the RAG chat backend and is intersected with server-computed ACL scope.
- Knowledge-base DELETE and document DELETE already existed and are soft deletes.
- Knowledge-base delete does not physically delete OGX data.
- Document delete preserves versions; the service only schedules/records the OGX cleanup boundary and does not synchronously remove remote files/indexes.
- Backend visibility implementation recognizes `private`, `department`, and `tenant_public`; the previous frontend `internal` value was not recognized by the visibility checker.
- Retrieval authorization is ACL-driven: KB retrieve grant means all documents; otherwise document grants are collected and enforced.

## Validation status
- Python source compilation (`python -m compileall backend/app`) passed.
- Backend pytest collection cannot complete in this container because `asyncpg` is not installed.
- Frontend build could not be completed because the uploaded archive contains no `node_modules`/lockfile and dependency installation timed out in this environment.

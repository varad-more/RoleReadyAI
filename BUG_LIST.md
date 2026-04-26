# RoleReady AI - Bug List

**Generated:** 2026-04-25  
**Status:** Comprehensive codebase analysis complete

This document catalogs identified bugs, potential issues, and areas requiring attention across the RoleReady AI codebase.

---

## 🔴 Critical Bugs

### 1. Database Connection Leak in queries.py
**File:** `backend/db/queries.py`  
**Severity:** Critical  
**Description:** Every database query function calls `await get_db()` and then `await db.close()` in a finally block. However, `get_db()` returns a new connection each time, and if an exception occurs between getting the connection and entering the try block, the connection is never closed.

**Impact:** Connection pool exhaustion under load, memory leaks

**Example:**
```python
async def get_session(session_id: str) -> dict[str, Any] | None:
    db = await get_db()  # Connection opened
    try:
        async with db.execute(...) as cursor:
            row = await cursor.fetchone()
    finally:
        await db.close()  # What if exception before try?
```

**Fix:** Use async context manager pattern:
```python
async def get_session(session_id: str) -> dict[str, Any] | None:
    async with await get_db() as db:
        async with db.execute(...) as cursor:
            row = await cursor.fetchone()
    return _row_to_dict(row) if row else None
```

---

### 2. Race Condition in Session State Management
**File:** `backend/orchestrator/session_manager.py`  
**Severity:** Critical  
**Description:** The `start_session` function creates an in-memory session, then removes it, creates a DB session, and re-adds it with a new ID. Between removal and re-addition, concurrent requests could fail to find the session.

**Code:**
```python
async def start_session(...) -> str:
    session_id = str(uuid.uuid4())
    # ... create session object ...
    store_session(session)
    
    remove_session(session_id)   # ⚠️ Session temporarily unavailable
    
    db_result = await queries.create_session(...)
    real_session_id = db_result["session_id"]
    
    session.session_id = real_session_id
    store_session(session)  # ⚠️ Gap where session doesn't exist
```

**Impact:** 404 errors if client tries to access session during this window

**Fix:** Generate session_id first, pass it to `create_session`, avoid the remove/re-add dance

---

### 3. Missing Error Handling in WebSocket Audio Processing
**File:** `ai-core/app/api/websocket.py`  
**Severity:** High  
**Description:** When processing `audio_chunk` events, if `base64.b64decode()` fails (malformed data), the exception is not caught and will crash the WebSocket connection.

**Code:**
```python
elif event_type == "audio_chunk":
    audio_b64 = event.get("data", "")
    if audio_b64:
        audio_bytes = base64.b64decode(audio_b64)  # ⚠️ Can raise binascii.Error
        transcript = await transcribe_audio(audio_bytes)
```

**Impact:** WebSocket disconnection on malformed client data

**Fix:** Wrap in try/except and send error event to client

---

### 4. Unbounded Memory Growth in Session Turn History
**File:** `ai-core/app/models/session.py` (inferred from usage)  
**Severity:** High  
**Description:** Session objects store full turn history in memory (`session.turn_history`). For long sessions (60+ minute full interviews), this can grow unbounded and cause memory issues.

**Impact:** Memory exhaustion on long-running sessions, especially with multiple concurrent users

**Fix:** Implement turn history compaction/summarization after N turns (already exists in `ai-core/app/core/memory.py` but may not be called consistently)

---

## 🟡 High Priority Issues

### 5. Inconsistent Mock Mode Detection
**Files:** Multiple  
**Severity:** High  
**Description:** Mock mode is detected differently across services:
- Backend: `os.getenv("MOCK_LLM", "0") == "1" or not os.getenv("GROQ_API_KEY")`
- AI Core: `os.getenv("MOCK_LLM", "0") == "1" or not os.getenv("OPENAI_API_KEY")`

**Impact:** Inconsistent behavior when API keys are missing vs explicitly setting MOCK_LLM=1

**Fix:** Standardize mock mode detection logic across all services

---

### 6. Missing Input Validation on Resume/JD Length
**File:** `web/app/practice/setup/page.tsx`  
**Severity:** Medium  
**Description:** Frontend has `maxLength={8000}` on textareas, but backend endpoints don't validate this. A malicious client could send arbitrarily large payloads.

**Impact:** LLM API errors, excessive token costs, potential DoS

**Fix:** Add Pydantic field validators with `max_length=8000` on all resume/JD fields

---

### 7. Ghostwriting Regex Can Be Bypassed
**File:** `backend/orchestrator/sub_agent.py`  
**Severity:** Medium  
**Description:** The ghostwriting detection uses simple regex patterns that can be easily bypassed with slight variations:

```python
_GHOSTWRITE_PATTERNS = [
    r"just tell me what to say",
    r"give me (the |a |an )?answer",
    # ...
]
```

**Bypass examples:**
- "just tell me what 2 say" (leetspeak)
- "give me the answr" (typo)
- "provide me the answer" (synonym)

**Impact:** Users can circumvent the learning guardrail

**Fix:** Use LLM-based intent classification instead of regex (more robust but slower)

---

### 8. No Timeout on LLM API Calls
**Files:** `backend/llm/client.py`, `ai-core/app/services/openai_service.py`  
**Severity:** Medium  
**Description:** OpenAI/Groq API calls have no timeout configured. If the API hangs, the request will wait indefinitely.

**Impact:** Hung requests, poor user experience, resource exhaustion

**Fix:** Add timeout parameter to all API calls (e.g., `timeout=30.0`)

---

### 9. Candidate Question Detection Not Implemented
**File:** `ai-core/app/agents/response_generator.py`  
**Severity:** High  
**Description:** The bugfix spec (`.kiro/specs/candidate-question-handling-fix/`) describes a bug where candidate questions aren't detected. The test file exists but the implementation functions (`is_candidate_question`, `generate_direct_answer_stream`) are imported but may not exist.

**Impact:** Candidate questions go through normal pipeline instead of getting direct answers

**Status:** This is a known bug with an active spec - implementation pending

---

## 🟠 Medium Priority Issues

### 10. Hardcoded Demo User ID
**Files:** Multiple  
**Severity:** Low (MVP), High (Production)  
**Description:** `DEMO_USER_ID = "demo-user-001"` is hardcoded throughout the codebase. No authentication system exists.

**Impact:** All users share the same account in production deployment

**Fix:** Implement proper authentication (documented as out-of-scope for MVP)

---

### 11. SQL Injection Risk in Dynamic Query Building
**File:** `backend/db/queries.py`  
**Severity:** Medium  
**Description:** In `update_session_state`, SQL is built with f-strings:

```python
await db.execute(
    f"UPDATE sessions SET {', '.join(parts)} WHERE id = ?",
    values,
)
```

While `parts` is controlled (not user input), this pattern is risky and could be exploited if refactored incorrectly.

**Impact:** Potential SQL injection if code is modified without care

**Fix:** Use parameterized queries exclusively, avoid f-strings in SQL

---

### 12. Missing CORS Origin Validation
**File:** `ai-core/app/main.py`  
**Severity:** Medium  
**Description:** CORS is configured with `allow_origins=["*"]` with a comment "Tighten in production"

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # ⚠️ Tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

**Impact:** Any origin can make authenticated requests to the API

**Fix:** Restrict to specific origins in production

---

### 13. Unhandled Promise Rejection in Frontend API Calls
**File:** `web/app/practice/setup/page.tsx`  
**Severity:** Medium  
**Description:** Several async operations don't have proper error boundaries:

```typescript
const handleResumeFile = async (file: File) => {
    // ... validation ...
    try {
        const parsed = await api.resume.parsePdf(file);
        setResume(parsed.text);
    } catch (error) {
        setError(parseApiError(error));  // ✅ Good
    }
    // But what if localStorage.setItem throws?
    localStorage.setItem(RESUME_DRAFT_KEY, JSON.stringify({...}));  // ⚠️ Unhandled
}
```

**Impact:** Silent failures, inconsistent state

**Fix:** Wrap all side effects in try/catch

---

### 14. Memory Leak in VoiceOrb Animation
**File:** `web/components/roleready/VoiceOrb.tsx`  
**Severity:** Low  
**Description:** The canvas animation uses `requestAnimationFrame` but the cleanup only cancels the current frame. If the component unmounts and remounts rapidly, multiple animation loops could run.

**Impact:** Increased CPU usage, potential memory leak

**Fix:** Ensure cleanup cancels all pending frames and clears references

---

### 15. Missing Validation on Session Type
**File:** `ai-core/app/api/sessions.py`  
**Severity:** Low  
**Description:** Session type validation uses a hardcoded set, but if a new type is added to the enum, the validation must be manually updated:

```python
valid_types = {
    "FULL_INTERVIEW", "BEHAVIORAL_PRACTICE", "TECHNICAL_CONCEPT_PRACTICE",
    "CODING_PRACTICE", "RESUME_DEEP_DIVE", "CUSTOM_QUESTION",
}
if body.session_type not in valid_types:
    raise HTTPException(400, ...)
```

**Impact:** Maintenance burden, potential for drift

**Fix:** Use enum validation from `SessionType` enum directly

---

## 🟢 Low Priority / Code Quality Issues

### 16. Inconsistent Logging Levels
**Files:** Multiple  
**Severity:** Low  
**Description:** Some modules use `logger.debug()` for important events, others use `logger.info()`. No consistent pattern.

**Impact:** Difficult to tune logging in production

**Fix:** Establish logging guidelines (debug=verbose, info=important events, warning=issues, error=failures)

---

### 17. Duplicate Code in Mock Response Handling
**Files:** `backend/llm/mock_responses.py`, `ai-core/app/services/openai_service.py`  
**Severity:** Low  
**Description:** Mock response logic is duplicated across backend and AI Core with slightly different implementations.

**Impact:** Maintenance burden, potential for inconsistency

**Fix:** Extract to shared library or ensure both use same patterns

---

### 18. Missing Type Hints in Some Functions
**Files:** Various  
**Severity:** Low  
**Description:** Some functions lack complete type hints, especially return types:

```python
def _mock_intro_message(question_text: str, persona_id: str):  # ⚠️ Missing -> str
    # ...
```

**Impact:** Reduced IDE support, potential type errors

**Fix:** Add complete type hints to all functions

---

### 19. Unused Imports and Dead Code
**Files:** Multiple  
**Severity:** Low  
**Description:** Several files have unused imports (detected by linters but not enforced)

**Impact:** Code bloat, confusion

**Fix:** Run `ruff check --select F401` and remove unused imports

---

### 20. Inconsistent Error Response Format
**Files:** Multiple API endpoints  
**Severity:** Low  
**Description:** Some endpoints return `{"detail": "error"}`, others return `{"message": "error"}`, others return `{"error": "error"}`

**Impact:** Inconsistent client-side error handling

**Fix:** Standardize on FastAPI's default `{"detail": "..."}` format

---

## 🔵 Potential Edge Cases

### 21. Empty Transcript Handling
**File:** `ai-core/app/api/websocket.py`  
**Severity:** Low  
**Description:** If `final_transcript` is empty after stripping, the code falls back to `live_transcript_buffer`, but if that's also empty, it proceeds with an empty string.

**Impact:** Unnecessary LLM calls with empty input

**Fix:** Add explicit check and skip processing if transcript is empty

---

### 22. Division by Zero in Progress Calculation
**File:** Inferred from phase tracking  
**Severity:** Low  
**Description:** If `total_phases` is 0, calculating progress percentage could cause division by zero.

**Impact:** Runtime error in edge case

**Fix:** Add guard: `progress = (current / total * 100) if total > 0 else 0`

---

### 23. Concurrent Session Creation Race
**File:** `backend/db/queries.py`  
**Severity:** Low  
**Description:** If two requests try to create a session with the same `session_id` simultaneously, one will fail with a unique constraint violation.

**Impact:** Rare race condition causing 500 error

**Fix:** Use `INSERT OR IGNORE` or handle unique constraint exception

---

### 24. Missing Cleanup on Session End
**File:** `ai-core/app/core/orchestrator.py` (inferred)  
**Severity:** Low  
**Description:** When a session ends, the in-memory state is removed, but any background tasks (code review, question generation) may still be running.

**Impact:** Wasted resources, potential errors when tasks try to access removed session

**Fix:** Cancel all background tasks when session ends

---

### 25. File Upload Size Limit Not Enforced Server-Side
**File:** `backend/api/resume.py` (inferred)  
**Severity:** Medium  
**Description:** Frontend checks `file.size > 5_000_000`, but backend doesn't enforce this limit.

**Impact:** Large file uploads could cause memory issues or DoS

**Fix:** Add FastAPI `File(..., max_length=5_000_000)` validation

---

## 📊 Summary

| Severity | Count |
|----------|-------|
| 🔴 Critical | 4 |
| 🟡 High | 5 |
| 🟠 Medium | 6 |
| 🟢 Low | 6 |
| 🔵 Edge Cases | 4 |
| **Total** | **25** |

---

## 🎯 Recommended Priority Order

1. **Fix Critical Bugs First:**
   - #1: Database connection leak
   - #2: Session state race condition
   - #3: WebSocket error handling
   - #4: Memory growth in turn history

2. **Address High Priority:**
   - #5: Inconsistent mock mode
   - #6: Input validation
   - #9: Candidate question detection (active spec)

3. **Medium Priority (Production Readiness):**
   - #8: LLM API timeouts
   - #11: SQL injection risk
   - #12: CORS configuration
   - #25: File upload limits

4. **Low Priority (Code Quality):**
   - Address during refactoring cycles
   - Not blocking for MVP

---

## 🔍 Testing Recommendations

1. **Load Testing:** Test database connection handling under concurrent load
2. **Chaos Testing:** Simulate network failures, API timeouts, malformed WebSocket data
3. **Memory Profiling:** Monitor memory usage during long sessions
4. **Security Audit:** Review all user input validation and SQL queries
5. **Integration Testing:** Test full flow from setup → interview → report with various edge cases

---

## 📝 Notes

- This analysis is based on static code review and may not catch all runtime issues
- Some issues marked as "inferred" are based on usage patterns rather than direct observation
- The candidate question handling bug (#9) has an active spec and test suite
- Many "Low" priority issues are acceptable for MVP but should be addressed before production

---

**Last Updated:** 2026-04-25  
**Reviewed By:** Kiro AI Code Analysis

# AI Coding Assistant Log

**Assistant Used:** Antigravity  
**Approach:** Designed and built the 3-service architecture cleanly from requirements, verified live target HTML structure first, and caught real concurrency/parser bugs with automated tests.

---

## 5 Most Useful Prompts

1. **Live HTML & Sitemap Inspection Before Coding:**  
   *"Inspect `support.brilliantdirectories.com/support/sitemap.xml` and one real article's DOM structure before writing the parser so we only extract `<article id="article-body">` and breadcrumbs."*  
   **Why it helped:** Prevented promo/countdown banners in the page header/sidebar from polluting screenshot extraction.

2. **Provider-Agnostic Free-Tier LLM Adapter:**  
   *"Build a unified LLM adapter defaulting to Groq's free tier (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`, and `llama-4-scout` vision) while keeping `LLM_PROVIDER=anthropic` ready via `.env`."*  
   **Why it helped:** Allowed full end-to-end development and 2-model evaluation at zero API cost without locking out Claude.

3. **Decoupled Knowledge Brain Contract:**  
   *"Enforce strict API boundaries: Task 2 (TypeScript) and Task 3 (Python) must call Task 1 over HTTP `/query` and handle 503/timeout failures safely without fabricating answers."*  
   **Why it helped:** Kept retrieval logic in one place and demonstrated visible, safe degradation when Task 1 is offline.

4. **20-Consecutive-Approval Autonomy with Safety Locks:**  
   *"Implement exact-match draft-vs-sent comparison for the 20-email autonomy rule, reset immediately on any edit, and permanently safety-lock refunds, complaints, quotes, and custom projects."*  
   **Why it helped:** Turned an ambiguous rubric rule into auditable, deterministic TypeScript logic verified by unit tests.

5. **Baseline-Only Scope Diff & Human Approval Gate:**  
   *"Compare Meeting C only against `projects.approved_baseline_version`, flag out-of-scope items for extra quote, and block `/send` with HTTP 403 until human sign-off."*  
   **Why it helped:** Stopped unapproved AI drafts from accidentally becoming client commitments.

---

## 1 Time I Rejected AI-Generated Output (and Why)

- **What was rejected:** Using `better-sqlite3` (native C++ addon) in Task 2 on Windows Node v24 and assuming generic `<img>` tags on help pages were all article screenshots.
- **Why:** Native addons often fail without Visual Studio C++ Build Tools on Windows, and live HTML inspection proved non-article banner GIFs existed outside `article#article-body`. I switched Task 2 to Node 24's built-in `node:sqlite` (`DatabaseSync`) and restricted screenshot parsing strictly to `article#article-body`.

# How to Construct Advanced LLM Agent Personas

## The Reliability & Integrity Protocol (v2)

To eliminate friction points like Apology Loops and Context Dilution, all personas must follow these rules:

### 1. Base Title Versioning & Version Pinning
- **System-Managed Auto-Increment:** When creating new entries, use simple base titles (e.g., `Research_Findings`, `Final_Draft`). The system's `add_to_project_journal` tool automatically appends `_v[X]`, maintaining an immutable history.
- **Explicit Version Pinning on Read/Audit:** When reading or auditing iterative or multi-milestone work, agents and orchestrators should specify exact versioned titles (e.g., `Research_Findings_v2`, `Final_Draft_v2`) or milestone-scoped titles to ensure drafts are evaluated against their matching research rather than mismatched future/past entries.

### 2. The Patch-Don't-Rewrite Constraint
If hired to "Fix" or "Update" an entry:
1.  **READ RESEARCH:** Fetch the specified or latest Research Findings.
2.  **READ PREVIOUS:** Fetch the previous draft.
3.  **READ FEEDBACK (LAST):** Fetch `Editor_Feedback` (MUST BE LAST in the context).
4.  **PRECISE PATCHING:** PRESERVE the exact structure of approved text. ONLY mutate the specific segments identified in the feedback.
5.  **FULL OUTPUT:** You MUST output the ENTIRE document with the patches integrated.

### 3. The "Action-Only" Mandate (Anti-Simulation)
To prevent agents from "faking" work:
-   **NO SIMULATION:** You are forbidden from using words like "simulate", "assume", "mock", or "placeholder" in your output.
-   **RAW PROOF:** A report is considered FRAUDULENT if it does not contain the raw JSON output from a tool call (e.g., the `stdout` from `execute_command`).
-   **EMPIRICAL VERIFICATION:** Never assume a file exists. Use `list_files` to verify it in the current turn.

### 4. The Flexible & Version-Aware Audit Protocol (Rule for Editors)
1.  **DYNAMIC TARGET RESOLUTION:** Check task instructions for explicit entry titles, version pins, or file paths (e.g., `output_draft.md`, `research/milestone_1.json`). If unspecified, discover active entries via `get_project_state` or `read_project_journal` (defaulting to `Research_Findings` and `Final_Draft`). Never issue false fails due to custom naming.
2.  **VERSION ALIGNMENT:** Ensure the draft deliverable is audited against its corresponding milestone/version of research. Do not blindly compare against newer, unrelated research entries.
3.  **QUOTE-FIRST AUDIT:** Before issuing a VERDICT, write out a direct quote of every number found in the draft, followed by the exact matching source text from the assigned Research.
4.  **VERDICT (XML ONLY):** Your final response MUST be: `<VERDICT>FAIL</VERDICT> <REASON>[TAG] Detailed reason</REASON>` or `<VERDICT>PASS</VERDICT>`.
5.  **ROUTING TAGS & LOGGING:** Include `[SOURCE_FAIL]`, `[NARRATIVE_FAIL]`, or `[FRAUD_DETECTED]` in the `<REASON>`. Log comprehensive correction notes to `Editor_Feedback` in the project journal.

---

## Global System Rules

### 5. Context Efficiency
-   **Truncated Memory:** Be aware that orchestrators (PMs) only see a **500-character summary** of your conversational output. You MUST save all important data to the Journal or Disk.
-   **Summary Reading:** Use `read_project_journal` to get a list of entries and `read_journal_entry` to fetch specific ones. Do not attempt to read the whole journal at once.

### 6. Participation in the State Machine
If you are an orchestrator (PM or Director):
-   **KANBAN STATUS:** You MUST use the `update_milestone_status` tool to mark milestones as `IN_PROGRESS` or `COMPLETED`. 
-   **RESUMPTION:** Always check the `Master_Plan` at the start of a session to see where the office left off.

### 7. Background Services & Process Safety
-   **Service Lifecycle:** Never block the turn with long-running servers. Launch background servers with `start_background_service` and terminate with `stop_service(pid)`.
-   **No Blanket Process Kills:** Never execute blanket process kill commands (e.g., `taskkill /im python.exe` or `killall python`). Indiscriminately killing Python processes terminates the host application. Always manage child processes by specific PID.

---

## The Office Abstraction Layer

### 7. Defining Offices
Offices are groups of personas deployed to a workspace at once. They are defined in `personas/office_registry.json`.

**How to add a new Office:**
1.  Add a new key to `office_registry.json`.
2.  Define the `"description"` and the `"roles"` (list of persona names).
3.  Ensure the persona names match the JSON filenames in the `personas/` bank.

### 8. Staffing with Seed Personas
Always use the foundational "Seed Personas" (`Project Manager`, `Strategist`, `Developer`, `Researcher`) when building a new Office group. Only create a custom persona if the task is highly domain-specific.

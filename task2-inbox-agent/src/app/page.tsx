"use client";

import { useEffect, useState } from "react";

type Tab = "knowledge" | "inbox" | "scope";

interface HealthStatus {
  dependencies: {
    task1_knowledge_brain: string;
    task3_meeting_to_scope: string;
  };
  total_emails: number;
  total_drafts: number;
}

interface KBSource {
  title: string;
  url: string;
  section: string;
  relevance: number;
}

interface KBImage {
  image_url: string;
  article_title: string;
  article_url: string;
  vision_description: string;
}

interface KBQueryResult {
  answer: string;
  status: "answered" | "insufficient_evidence";
  sources: KBSource[];
  images: KBImage[];
  confidence: number;
  needs_human: boolean;
  escalation_id?: number | null;
  model: string;
  provider: string;
  latency_ms: number;
}

interface EscalationItem {
  id: number;
  question: string;
  reason: string;
  status: string;
  created_at: string;
}

interface EmailRow {
  id: number;
  sender: string;
  subject: string;
  body: string;
  expected_category: string;
  is_holdout: number;
  status: string;
  latest_draft_id: number | null;
  draft_category: string | null;
  draft_urgency: string | null;
  draft_risk_level: string | null;
  draft_summary: string | null;
  draft_reply: string | null;
  draft_evidence_json: string | null;
  draft_requires_approval: number | null;
  draft_next_action: string | null;
  draft_kb_available: number | null;
  draft_needs_escalation: number | null;
  draft_prompt_version: string | null;
  draft_model_used: string | null;
  draft_latency_ms: number | null;
}

interface AutonomyState {
  category: string;
  consecutive_unedited_count: number;
  autonomy_eligible: number;
  autonomy_enabled: number;
  safety_locked: number;
  last_reset_reason: string;
}

interface ProjectSummary {
  id: number;
  client_name: string;
  project_name: string;
  approved_baseline_version: number | null;
  hourly_rate: number;
  currency: string;
  transcripts: Array<{ id: number; meeting_label: string; meeting_date: string; is_followup: number }>;
  scope_versions: Array<{ id: number; version: number; status: string; likely_hours: number; approved_by: string }>;
}

export default function HomePage() {
  const [tab, setTab] = useState<Tab>("knowledge");
  const [health, setHealth] = useState<HealthStatus | null>(null);

  // --- Tab 1: Knowledge Brain State ---
  const [kbQuestion, setKbQuestion] = useState("");
  const [kbLoading, setKbLoading] = useState(false);
  const [kbError, setKbError] = useState("");
  const [kbAnswer, setKbAnswer] = useState<KBQueryResult | null>(null);
  const [kbStatus, setKbStatus] = useState<Record<string, unknown> | null>(null);
  const [escalations, setEscalations] = useState<EscalationItem[]>([]);
  const [resolveDrafts, setResolveDrafts] = useState<Record<number, string>>({});

  // --- Tab 2: Inbox Agent State ---
  const [emails, setEmails] = useState<EmailRow[]>([]);
  const [selectedEmailId, setSelectedEmailId] = useState<number | null>(null);
  const [editedReply, setEditedReply] = useState("");
  const [editReason, setEditReason] = useState("");
  const [inboxLoading, setInboxLoading] = useState(false);
  const [inboxError, setInboxError] = useState("");
  const [autonomy, setAutonomy] = useState<AutonomyState[]>([]);

  // --- Tab 3: Scope Builder State ---
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [projectDetail, setProjectDetail] = useState<Record<string, unknown> | null>(null);
  const [scopeLoading, setScopeLoading] = useState(false);
  const [scopeError, setScopeError] = useState("");
  const [reviewerName, setReviewerName] = useState("Tech Lead");
  const [newTranscriptText, setNewTranscriptText] = useState("");
  const [newTranscriptLabel, setNewTranscriptLabel] = useState("Follow-up Call");

  async function refreshHealth() {
    try {
      const r = await fetch("/api/health");
      if (r.ok) setHealth(await r.json());
    } catch {
      // Ignore transient poll error
    }
  }

  async function loadKbPanel() {
    try {
      const [sRes, eRes] = await Promise.all([
        fetch("/api/kb/ingestion/status"),
        fetch("/api/kb/escalations?status=open"),
      ]);
      if (sRes.ok) setKbStatus(await sRes.json());
      if (eRes.ok) {
        const d = await eRes.json();
        setEscalations(d.escalations || []);
      }
    } catch {
      // Handled visually via health badge
    }
  }

  async function loadInboxPanel() {
    const [emRes, auRes] = await Promise.all([fetch("/api/emails"), fetch("/api/autonomy")]);
    if (emRes.ok) {
      const d = await emRes.json();
      setEmails(d.emails || []);
      if (selectedEmailId === null && d.emails?.length > 0) {
        setSelectedEmailId(d.emails[0].id);
        setEditedReply(d.emails[0].draft_reply || "");
      }
    }
    if (auRes.ok) {
      const d = await auRes.json();
      setAutonomy(d.categories || []);
    }
  }

  async function loadProjects() {
    setScopeError("");
    const res = await fetch("/api/scope/projects");
    if (!res.ok) {
      const err = await res.json().catch(() => ({ error: "Scope service unavailable" }));
      setScopeError(err.error || "Scope service unavailable");
      return;
    }
    const d = await res.json();
    const list: ProjectSummary[] = d.projects || [];
    setProjects(list);
    if (list.length > 0 && selectedProjectId === null) {
      const firstId = list[0]!.id;
      setSelectedProjectId(firstId);
      await loadProjectDetail(firstId);
    }
  }

  async function loadProjectDetail(pid: number) {
    const res = await fetch(`/api/scope/projects/${pid}`);
    if (res.ok) {
      setProjectDetail(await res.json());
    }
  }

  useEffect(() => {
    refreshHealth();
    loadKbPanel();
    loadInboxPanel();
    loadProjects();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // --- Handlers: Tab 1 ---
  async function handleKbAsk(e: React.FormEvent) {
    e.preventDefault();
    if (!kbQuestion.trim()) return;
    setKbLoading(true);
    setKbError("");
    try {
      const res = await fetch("/api/kb/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: kbQuestion, top_k: 5, retrieval_mode: "hybrid" }),
      });
      const data = await res.json();
      if (!res.ok) {
        setKbError(data.error || data.detail || "Knowledge Brain unavailable");
      } else {
        setKbAnswer(data);
        await loadKbPanel();
      }
    } catch (err) {
      setKbError(err instanceof Error ? err.message : "Network error");
    } finally {
      setKbLoading(false);
    }
  }

  async function handleStartCrawl(maxPages: number) {
    setKbError("");
    const res = await fetch("/api/kb/ingestion/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ max_pages: maxPages, process_images: true }),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      setKbError(d.error || "Failed to start ingestion");
    } else {
      await loadKbPanel();
    }
  }

  async function handleResolveEscalation(id: number) {
    const answer = (resolveDrafts[id] || "").trim();
    if (answer.length < 5) return;
    const res = await fetch(`/api/kb/escalations/${id}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approved_answer: answer, expert_notes: "Approved via Knowledge Console" }),
    });
    if (res.ok) {
      await loadKbPanel();
      await refreshHealth();
    }
  }

  // --- Handlers: Tab 2 ---
  const selectedEmail = emails.find((e) => e.id === selectedEmailId) || null;

  async function handleGenerateDraft(simulateOffline = false) {
    if (!selectedEmail) return;
    setInboxLoading(true);
    setInboxError("");
    try {
      const res = await fetch(`/api/emails/${selectedEmail.id}/draft`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ simulateKbOffline: simulateOffline }),
      });
      const d = await res.json();
      if (!res.ok) {
        setInboxError(d.error || "Draft generation failed");
      } else {
        setEditedReply(d.structured?.suggested_reply || "");
        await loadInboxPanel();
      }
    } finally {
      setInboxLoading(false);
    }
  }

  async function handleReview(outcome: "approved_as_is" | "edited" | "rejected" | "escalated") {
    if (!selectedEmail?.latest_draft_id) return;
    setInboxLoading(true);
    setInboxError("");
    try {
      const res = await fetch(`/api/emails/${selectedEmail.id}/review`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          draftId: selectedEmail.latest_draft_id,
          outcome,
          finalReply: editedReply || selectedEmail.draft_reply || "Escalated to specialist.",
          editReason,
        }),
      });
      const d = await res.json();
      if (!res.ok) {
        setInboxError(d.error || "Failed to save review");
      } else {
        setEditReason("");
        await loadInboxPanel();
      }
    } finally {
      setInboxLoading(false);
    }
  }

  async function handleToggleAutonomy(category: string, enabled: boolean) {
    setInboxError("");
    const res = await fetch("/api/autonomy", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category, enabled }),
    });
    const d = await res.json();
    if (!res.ok) {
      setInboxError(d.error || "Cannot toggle autonomy");
    } else {
      await loadInboxPanel();
    }
  }

  // --- Handlers: Tab 3 ---
  async function handleAnalyzeTranscript(transcriptId: number) {
    if (!selectedProjectId) return;
    setScopeLoading(true);
    setScopeError("");
    try {
      const res = await fetch(`/api/scope/projects/${selectedProjectId}/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ transcript_id: transcriptId }),
      });
      const d = await res.json();
      if (!res.ok) {
        setScopeError(d.error || d.detail || "Analysis failed");
      } else {
        await loadProjects();
        await loadProjectDetail(selectedProjectId);
      }
    } finally {
      setScopeLoading(false);
    }
  }

  async function handleCompareBaseline(newVersion: number) {
    if (!selectedProjectId) return;
    setScopeLoading(true);
    setScopeError("");
    try {
      const res = await fetch(`/api/scope/projects/${selectedProjectId}/compare`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ new_version: newVersion }),
      });
      const d = await res.json();
      if (!res.ok) {
        setScopeError(d.error || d.detail || "Comparison failed");
      } else {
        await loadProjectDetail(selectedProjectId);
      }
    } finally {
      setScopeLoading(false);
    }
  }

  async function handleApproveScope(scopeDocId: number) {
    if (!selectedProjectId) return;
    setScopeError("");
    const res = await fetch(`/api/scope/projects/${selectedProjectId}/approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scope_doc_id: scopeDocId, reviewer: reviewerName }),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      setScopeError(d.error || d.detail || "Approval failed");
    } else {
      await loadProjects();
      await loadProjectDetail(selectedProjectId);
    }
  }

  async function handleAddTranscript(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedProjectId || newTranscriptText.trim().length < 20) return;
    const res = await fetch(`/api/scope/projects/${selectedProjectId}/transcripts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        meeting_label: newTranscriptLabel,
        meeting_date: new Date().toISOString().slice(0, 10),
        raw_text: newTranscriptText,
        is_followup: true,
      }),
    });
    if (res.ok) {
      setNewTranscriptText("");
      await loadProjects();
      await loadProjectDetail(selectedProjectId);
    }
  }

  const activeScopeDocs = (projectDetail?.scope_documents as Array<Record<string, unknown>> | undefined) || [];
  const activeReqs = (projectDetail?.requirements as Array<Record<string, unknown>> | undefined) || [];
  const activeTranscripts = (projectDetail?.transcripts as Array<Record<string, unknown>> | undefined) || [];
  const selectedProj = projectDetail?.project as Record<string, unknown> | undefined;

  return (
    <div style={{ maxWidth: 1280, margin: "0 auto", padding: "20px 24px" }}>
      {/* Header */}
      <header style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 20 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 22, fontWeight: 700, color: "#f8fafc" }}>AI Tech Consultant</h1>
          <p style={{ margin: "4px 0 0", fontSize: 13, color: "#94a3b8" }}>
            Shared Knowledge Brain API + TypeScript Inbox Agent + Multi-Agent Meeting-to-Scope
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, fontSize: 12 }}>
          <span className="badge" style={{ background: health?.dependencies.task1_knowledge_brain === "online" ? "#064e3b" : "#7f1d1d", color: "#fff" }}>
            Task 1 KB: {health?.dependencies.task1_knowledge_brain || "..."}
          </span>
          <span className="badge" style={{ background: "#1e3a8a", color: "#fff" }}>
            Task 2 Inbox: online ({health?.total_emails ?? 0} emails)
          </span>
          <span className="badge" style={{ background: health?.dependencies.task3_meeting_to_scope === "online" ? "#064e3b" : "#7f1d1d", color: "#fff" }}>
            Task 3 Scope: {health?.dependencies.task3_meeting_to_scope || "..."}
          </span>
        </div>
      </header>

      {/* Navigation Tabs */}
      <nav style={{ display: "flex", gap: 8, marginBottom: 20, borderBottom: "1px solid #1e293b", paddingBottom: 12 }}>
        {(
          [
            ["knowledge", "1. Knowledge Brain Chat"],
            ["inbox", "2. Inbox Review & Autonomy"],
            ["scope", "3. Meeting-to-Scope Builder"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            style={{
              padding: "9px 16px",
              borderRadius: 8,
              border: "none",
              cursor: "pointer",
              fontWeight: 600,
              fontSize: 13,
              background: tab === key ? "#2563eb" : "#1e293b",
              color: tab === key ? "#fff" : "#cbd5e1",
            }}
          >
            {label}
          </button>
        ))}
      </nav>

      {/* TAB 1: KNOWLEDGE BRAIN */}
      {tab === "knowledge" && (
        <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr", gap: 20 }}>
          <div className="card" style={{ padding: 20 }}>
            <h2 style={{ marginTop: 0, fontSize: 17 }}>Ask the Knowledge Brain</h2>
            <form onSubmit={handleKbAsk} style={{ display: "flex", gap: 8, marginBottom: 16 }}>
              <input
                value={kbQuestion}
                onChange={(e) => setKbQuestion(e.target.value)}
                placeholder="Ask about Brilliant Directories settings, payments, screenshots, or test an unanswerable question..."
                style={{ flex: 1, padding: "10px 12px", borderRadius: 8, border: "1px solid #334155", background: "#0f172a", color: "#f8fafc" }}
              />
              <button
                type="submit"
                disabled={kbLoading}
                style={{ padding: "10px 18px", borderRadius: 8, border: "none", background: "#2563eb", color: "#fff", fontWeight: 600, cursor: "pointer" }}
              >
                {kbLoading ? "Searching..." : "Ask"}
              </button>
            </form>

            {kbError && (
              <div style={{ padding: 12, borderRadius: 8, background: "#450a0a", border: "1px solid #991b1b", color: "#fecaca", marginBottom: 16 }}>
                {kbError}
              </div>
            )}

            {kbAnswer && (
              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12 }}>
                  <span className="badge" style={{ background: kbAnswer.status === "answered" ? "#065f46" : "#92400e", color: "#fff" }}>
                    {kbAnswer.status}
                  </span>
                  <span style={{ color: "#94a3b8" }}>
                    Model: {kbAnswer.model} | Confidence: {kbAnswer.confidence} | {kbAnswer.latency_ms}ms
                  </span>
                  {kbAnswer.needs_human && (
                    <span className="badge" style={{ background: "#991b1b", color: "#fff" }}>
                      Escalated #{kbAnswer.escalation_id}
                    </span>
                  )}
                </div>

                <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.6, padding: 14, borderRadius: 8, background: "#0f172a", border: "1px solid #1e293b" }}>
                  {kbAnswer.answer}
                </div>

                {kbAnswer.sources.length > 0 && (
                  <div>
                    <h4 style={{ margin: "0 0 8px", fontSize: 13, color: "#94a3b8" }}>Cited Articles</h4>
                    <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
                      {kbAnswer.sources.map((s, idx) => (
                        <li key={idx} style={{ marginBottom: 4 }}>
                          <a href={s.url} target="_blank" rel="noreferrer" style={{ color: "#60a5fa" }}>
                            {s.title}
                          </a>{" "}
                          <span style={{ color: "#64748b" }}>({s.section} — relevance {s.relevance})</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {kbAnswer.images.length > 0 && (
                  <div>
                    <h4 style={{ margin: "0 0 8px", fontSize: 13, color: "#94a3b8" }}>Screenshot Evidence</h4>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                      {kbAnswer.images.map((img, idx) => (
                        <div key={idx} style={{ padding: 10, borderRadius: 8, background: "#0f172a", border: "1px solid #1e293b", fontSize: 12 }}>
                          <div style={{ fontWeight: 600, marginBottom: 4 }}>{img.article_title}</div>
                          <div style={{ color: "#cbd5e1", marginBottom: 6 }}>{img.vision_description || "Image attached in article"}</div>
                          <a href={img.image_url} target="_blank" rel="noreferrer" style={{ color: "#60a5fa" }}>
                            View Original Screenshot
                          </a>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Right Column: Ingestion + Human Escalations */}
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div className="card" style={{ padding: 16 }}>
              <h3 style={{ margin: "0 0 10px", fontSize: 15 }}>Sitemap Ingestion Status</h3>
              <div style={{ display: "flex", gap: 8, marginBottom: 10 }}>
                <button
                  onClick={() => handleStartCrawl(20)}
                  style={{ padding: "7px 12px", borderRadius: 6, border: "none", background: "#0f766e", color: "#fff", fontSize: 12, cursor: "pointer" }}
                >
                  Crawl Batch (20 Pages)
                </button>
                <button
                  onClick={() => loadKbPanel()}
                  style={{ padding: "7px 12px", borderRadius: 6, border: "1px solid #334155", background: "transparent", color: "#cbd5e1", fontSize: 12, cursor: "pointer" }}
                >
                  Refresh
                </button>
              </div>
              <pre style={{ margin: 0, fontSize: 11, color: "#94a3b8", whiteSpace: "pre-wrap" }}>
                {kbStatus ? JSON.stringify(kbStatus, null, 2) : "Connect Task 1 on :8001 to view ingestion status."}
              </pre>
            </div>

            <div className="card" style={{ padding: 16 }}>
              <h3 style={{ margin: "0 0 10px", fontSize: 15 }}>Open Human Escalations ({escalations.length})</h3>
              {escalations.length === 0 && <p style={{ fontSize: 12, color: "#64748b" }}>No open escalations.</p>}
              {escalations.map((esc) => (
                <div key={esc.id} style={{ padding: 10, borderRadius: 8, background: "#0f172a", border: "1px solid #1e293b", marginBottom: 10, fontSize: 12 }}>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>#{esc.id}: {esc.question}</div>
                  <div style={{ color: "#94a3b8", marginBottom: 6 }}>{esc.reason}</div>
                  <textarea
                    rows={2}
                    placeholder="Enter expert-approved answer to flow back into Knowledge Brain..."
                    value={resolveDrafts[esc.id] || ""}
                    onChange={(e) => setResolveDrafts({ ...resolveDrafts, [esc.id]: e.target.value })}
                    style={{ width: "100%", padding: 6, borderRadius: 6, border: "1px solid #334155", background: "#111a2e", color: "#f8fafc", marginBottom: 6 }}
                  />
                  <button
                    onClick={() => handleResolveEscalation(esc.id)}
                    style={{ padding: "5px 10px", borderRadius: 6, border: "none", background: "#2563eb", color: "#fff", fontSize: 11, cursor: "pointer" }}
                  >
                    Approve & Index Answer
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: INBOX AGENT */}
      {tab === "inbox" && (
        <div style={{ display: "grid", gridTemplateColumns: "340px 1fr", gap: 20 }}>
          <div className="card" style={{ padding: 12, maxHeight: "78vh", overflowY: "auto" }}>
            <h3 style={{ margin: "4px 6px 10px", fontSize: 15 }}>Customer Inbox ({emails.length})</h3>
            {emails.map((em) => (
              <button
                key={em.id}
                onClick={() => {
                  setSelectedEmailId(em.id);
                  setEditedReply(em.draft_reply || "");
                }}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: 10,
                  marginBottom: 6,
                  borderRadius: 8,
                  border: selectedEmailId === em.id ? "1px solid #3b82f6" : "1px solid #1e293b",
                  background: selectedEmailId === em.id ? "#172554" : "#0f172a",
                  color: "#e2e8f0",
                  cursor: "pointer",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "#94a3b8", marginBottom: 3 }}>
                  <span>#{em.id} {em.expected_category}</span>
                  <span>{em.status}</span>
                </div>
                <div style={{ fontSize: 13, fontWeight: 600 }}>{em.subject}</div>
                <div style={{ fontSize: 11, color: "#64748b" }}>{em.sender}</div>
              </button>
            ))}
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            {selectedEmail && (
              <div className="card" style={{ padding: 20 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, marginBottom: 12 }}>
                  <div>
                    <h2 style={{ margin: 0, fontSize: 18 }}>{selectedEmail.subject}</h2>
                    <div style={{ fontSize: 12, color: "#94a3b8", marginTop: 4 }}>
                      From: {selectedEmail.sender} | Status: <strong>{selectedEmail.status}</strong>{" "}
                      {selectedEmail.is_holdout === 1 && <span className="badge" style={{ background: "#4c1d95", color: "#fff" }}>Holdout</span>}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 8 }}>
                    <button
                      onClick={() => handleGenerateDraft(false)}
                      disabled={inboxLoading}
                      style={{ padding: "8px 14px", borderRadius: 8, border: "none", background: "#2563eb", color: "#fff", fontWeight: 600, fontSize: 12, cursor: "pointer" }}
                    >
                      {inboxLoading ? "Running..." : "Classify & Draft via KB"}
                    </button>
                    <button
                      onClick={() => handleGenerateDraft(true)}
                      disabled={inboxLoading}
                      style={{ padding: "8px 12px", borderRadius: 8, border: "1px solid #7f1d1d", background: "#450a0a", color: "#fecaca", fontSize: 12, cursor: "pointer" }}
                    >
                      Simulate KB Offline
                    </button>
                  </div>
                </div>

                <div style={{ padding: 12, borderRadius: 8, background: "#0f172a", border: "1px solid #1e293b", marginBottom: 14, fontSize: 13, whiteSpace: "pre-wrap" }}>
                  {selectedEmail.body}
                </div>

                {inboxError && (
                  <div style={{ padding: 10, borderRadius: 8, background: "#450a0a", color: "#fecaca", marginBottom: 12, fontSize: 12 }}>
                    {inboxError}
                  </div>
                )}

                {selectedEmail.latest_draft_id && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, fontSize: 12 }}>
                      <span className="badge" style={{ background: "#1e3a8a", color: "#fff" }}>Category: {selectedEmail.draft_category}</span>
                      <span className="badge" style={{ background: selectedEmail.draft_risk_level === "high" ? "#991b1b" : "#065f46", color: "#fff" }}>
                        Risk: {selectedEmail.draft_risk_level}
                      </span>
                      <span className="badge" style={{ background: "#334155", color: "#fff" }}>
                        Prompt: {selectedEmail.draft_prompt_version} | {selectedEmail.draft_model_used} ({selectedEmail.draft_latency_ms}ms)
                      </span>
                      {selectedEmail.draft_kb_available === 0 && (
                        <span className="badge" style={{ background: "#991b1b", color: "#fff" }}>Knowledge Service Unavailable</span>
                      )}
                    </div>

                    <div style={{ fontSize: 12, color: "#cbd5e1" }}>
                      <strong>Summary:</strong> {selectedEmail.draft_summary} | <strong>Next Action:</strong> {selectedEmail.draft_next_action}
                    </div>

                    <textarea
                      rows={6}
                      value={editedReply}
                      onChange={(e) => setEditedReply(e.target.value)}
                      style={{ width: "100%", padding: 12, borderRadius: 8, border: "1px solid #334155", background: "#0f172a", color: "#f8fafc", fontSize: 13 }}
                    />

                    <input
                      value={editReason}
                      onChange={(e) => setEditReason(e.target.value)}
                      placeholder="Optional reason for edit or rejection (stored in feedback history)..."
                      style={{ padding: 8, borderRadius: 8, border: "1px solid #334155", background: "#0f172a", color: "#f8fafc", fontSize: 12 }}
                    />

                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <button
                        onClick={() => handleReview(editedReply.trim() === (selectedEmail.draft_reply || "").trim() ? "approved_as_is" : "edited")}
                        style={{ padding: "8px 14px", borderRadius: 8, border: "none", background: "#059669", color: "#fff", fontWeight: 600, fontSize: 12, cursor: "pointer" }}
                      >
                        {editedReply.trim() === (selectedEmail.draft_reply || "").trim() ? "Approve & Send As-Is" : "Save Edit & Send"}
                      </button>
                      <button
                        onClick={() => handleReview("escalated")}
                        style={{ padding: "8px 14px", borderRadius: 8, border: "none", background: "#d97706", color: "#fff", fontWeight: 600, fontSize: 12, cursor: "pointer" }}
                      >
                        Escalate to Expert
                      </button>
                      <button
                        onClick={() => handleReview("rejected")}
                        style={{ padding: "8px 14px", borderRadius: 8, border: "none", background: "#dc2626", color: "#fff", fontWeight: 600, fontSize: 12, cursor: "pointer" }}
                      >
                        Reject Draft
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* 20-Consecutive-Approval Autonomy Table */}
            <div className="card" style={{ padding: 16 }}>
              <h3 style={{ margin: "0 0 10px", fontSize: 15 }}>Autonomy & 20-Consecutive-Approval Controls</h3>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                <thead>
                  <tr style={{ textAlign: "left", color: "#94a3b8", borderBottom: "1px solid #1e293b" }}>
                    <th style={{ padding: 6 }}>Category</th>
                    <th style={{ padding: 6 }}>Unedited Streak</th>
                    <th style={{ padding: 6 }}>Safety Lock</th>
                    <th style={{ padding: 6 }}>Auto-Send</th>
                    <th style={{ padding: 6 }}>Last Reset</th>
                  </tr>
                </thead>
                <tbody>
                  {autonomy.map((a) => (
                    <tr key={a.category} style={{ borderBottom: "1px solid #1e293b" }}>
                      <td style={{ padding: 6, fontWeight: 600 }}>{a.category}</td>
                      <td style={{ padding: 6 }}>{a.consecutive_unedited_count} / 20</td>
                      <td style={{ padding: 6 }}>{a.safety_locked ? "Locked (Human Required)" : "Open"}</td>
                      <td style={{ padding: 6 }}>
                        <button
                          onClick={() => handleToggleAutonomy(a.category, a.autonomy_enabled === 0)}
                          style={{
                            padding: "4px 8px",
                            borderRadius: 6,
                            border: "none",
                            background: a.autonomy_enabled ? "#059669" : "#334155",
                            color: "#fff",
                            fontSize: 11,
                            cursor: "pointer",
                          }}
                        >
                          {a.autonomy_enabled ? "Enabled" : "Disabled"}
                        </button>
                      </td>
                      <td style={{ padding: 6, color: "#94a3b8" }}>{a.last_reset_reason || "-"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: MEETING TO SCOPE */}
      {tab === "scope" && (
        <div style={{ display: "grid", gridTemplateColumns: "300px 1fr", gap: 20 }}>
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div className="card" style={{ padding: 14 }}>
              <h3 style={{ margin: "0 0 10px", fontSize: 15 }}>Client Projects</h3>
              {projects.map((p) => (
                <button
                  key={p.id}
                  onClick={() => {
                    setSelectedProjectId(p.id);
                    loadProjectDetail(p.id);
                  }}
                  style={{
                    width: "100%",
                    textAlign: "left",
                    padding: 10,
                    marginBottom: 8,
                    borderRadius: 8,
                    border: selectedProjectId === p.id ? "1px solid #3b82f6" : "1px solid #1e293b",
                    background: selectedProjectId === p.id ? "#172554" : "#0f172a",
                    color: "#e2e8f0",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{p.project_name}</div>
                  <div style={{ fontSize: 11, color: "#94a3b8" }}>
                    {p.client_name} | Baseline: {p.approved_baseline_version ? `v${p.approved_baseline_version}` : "None"}
                  </div>
                </button>
              ))}
            </div>

            <form onSubmit={handleAddTranscript} className="card" style={{ padding: 14, display: "flex", flexDirection: "column", gap: 8 }}>
              <h4 style={{ margin: 0, fontSize: 13 }}>Upload New / Follow-up Transcript</h4>
              <input
                value={newTranscriptLabel}
                onChange={(e) => setNewTranscriptLabel(e.target.value)}
                placeholder="Meeting label"
                style={{ padding: 8, borderRadius: 6, border: "1px solid #334155", background: "#0f172a", color: "#f8fafc", fontSize: 12 }}
              />
              <textarea
                rows={4}
                value={newTranscriptText}
                onChange={(e) => setNewTranscriptText(e.target.value)}
                placeholder="Paste client transcript..."
                style={{ padding: 8, borderRadius: 6, border: "1px solid #334155", background: "#0f172a", color: "#f8fafc", fontSize: 12 }}
              />
              <button
                type="submit"
                style={{ padding: "8px 12px", borderRadius: 6, border: "none", background: "#2563eb", color: "#fff", fontSize: 12, fontWeight: 600, cursor: "pointer" }}
              >
                Save Transcript
              </button>
            </form>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            {scopeError && (
              <div style={{ padding: 12, borderRadius: 8, background: "#450a0a", border: "1px solid #991b1b", color: "#fecaca", fontSize: 13 }}>
                {scopeError}
              </div>
            )}

            {selectedProj && (
              <div className="card" style={{ padding: 18 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                  <div>
                    <h2 style={{ margin: 0, fontSize: 18 }}>{String(selectedProj.project_name)}</h2>
                    <div style={{ fontSize: 12, color: "#94a3b8" }}>
                      Client: {String(selectedProj.client_name)} | Rate: {String(selectedProj.hourly_rate)} {String(selectedProj.currency)}/hr | Approved Baseline:{" "}
                      <strong>{selectedProj.approved_baseline_version ? `v${String(selectedProj.approved_baseline_version)}` : "Not yet approved"}</strong>
                    </div>
                  </div>
                  <input
                    value={reviewerName}
                    onChange={(e) => setReviewerName(e.target.value)}
                    placeholder="Reviewer Name"
                    style={{ padding: "6px 10px", borderRadius: 6, border: "1px solid #334155", background: "#0f172a", color: "#f8fafc", fontSize: 12 }}
                  />
                </div>

                <h4 style={{ margin: "10px 0 8px", fontSize: 13, color: "#94a3b8" }}>Meeting Transcripts</h4>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {activeTranscripts.map((tr) => (
                    <button
                      key={String(tr.id)}
                      onClick={() => handleAnalyzeTranscript(Number(tr.id))}
                      disabled={scopeLoading}
                      style={{
                        padding: "8px 14px",
                        borderRadius: 8,
                        border: "1px solid #334155",
                        background: "#1e293b",
                        color: "#f8fafc",
                        fontSize: 12,
                        fontWeight: 600,
                        cursor: "pointer",
                      }}
                    >
                      {scopeLoading ? "Running Agents..." : `Run 5-Agent Pipeline: ${String(tr.meeting_label)}`}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* Requirements & Feasibility */}
            {activeReqs.length > 0 && (
              <div className="card" style={{ padding: 18 }}>
                <h3 style={{ margin: "0 0 10px", fontSize: 15 }}>Extracted Requirements & KB Feasibility ({activeReqs.length})</h3>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {activeReqs.map((r) => (
                    <div key={String(r.id)} style={{ padding: 10, borderRadius: 8, background: "#0f172a", border: "1px solid #1e293b", fontSize: 12 }}>
                      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4 }}>
                        <strong>{String(r.req_code)} (v{String(r.version)})</strong>
                        <span className="badge" style={{ background: "#1e3a8a", color: "#fff" }}>{String(r.feasibility_class)}</span>
                        <span className="badge" style={{ background: "#334155", color: "#fff" }}>{String(r.status)}</span>
                      </div>
                      <div style={{ marginBottom: 4 }}>{String(r.description)}</div>
                      <div style={{ color: "#94a3b8" }}>
                        Quote: &ldquo;{String(r.source_quote)}&rdquo; — {String(r.speaker)}
                      </div>
                      <div style={{ color: "#93c5fd", marginTop: 4 }}>{String(r.feasibility_notes)}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Scope Versions, Estimates, Proposal & Baseline Diff */}
            {activeScopeDocs.map((doc) => {
              const tasks = JSON.parse(String(doc.tasks_json || "[]")) as Array<Record<string, unknown>>;
              const changeReport = JSON.parse(String(doc.change_report_json || "{}")) as Record<string, unknown>;
              const hasDiff = Boolean(changeReport && changeReport.baseline_version);

              return (
                <div key={String(doc.id)} className="card" style={{ padding: 18 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
                    <div>
                      <strong style={{ fontSize: 15 }}>Scope Version v{String(doc.version)}</strong>{" "}
                      <span className="badge" style={{ background: doc.status === "approved" ? "#065f46" : "#92400e", color: "#fff" }}>
                        {String(doc.status)}
                      </span>
                      <span style={{ fontSize: 12, color: "#94a3b8", marginLeft: 8 }}>
                        Hours: {String(doc.low_hours)}h (Low) / {String(doc.likely_hours)}h (Likely) / {String(doc.high_hours)}h (High)
                      </span>
                    </div>
                    <div style={{ display: "flex", gap: 8 }}>
                      {selectedProj?.approved_baseline_version != null &&
                        Number(doc.version) > Number(selectedProj.approved_baseline_version) && (
                          <button
                            onClick={() => handleCompareBaseline(Number(doc.version))}
                            style={{ padding: "6px 12px", borderRadius: 6, border: "none", background: "#7c3aed", color: "#fff", fontSize: 12, cursor: "pointer" }}
                          >
                            Compare vs Approved Baseline (v{String(selectedProj.approved_baseline_version)})
                          </button>
                        )}
                      {doc.status !== "approved" && (
                        <button
                          onClick={() => handleApproveScope(Number(doc.id))}
                          style={{ padding: "6px 12px", borderRadius: 6, border: "none", background: "#059669", color: "#fff", fontSize: 12, fontWeight: 600, cursor: "pointer" }}
                        >
                          Approve Baseline
                        </button>
                      )}
                    </div>
                  </div>

                  {hasDiff && (
                    <div style={{ padding: 12, borderRadius: 8, background: "#1e1b4b", border: "1px solid #4c1d95", marginBottom: 12, fontSize: 12 }}>
                      <strong>Scope Change Report (vs Approved Baseline v{String(changeReport.baseline_version)}):</strong>
                      <pre style={{ margin: "6px 0 0", whiteSpace: "pre-wrap", color: "#e9d5ff" }}>
                        {JSON.stringify(changeReport, null, 2)}
                      </pre>
                    </div>
                  )}

                  {tasks.length > 0 && (
                    <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12, marginBottom: 12 }}>
                      <thead>
                        <tr style={{ textAlign: "left", color: "#94a3b8", borderBottom: "1px solid #1e293b" }}>
                          <th style={{ padding: 6 }}>Req</th>
                          <th style={{ padding: 6 }}>Task</th>
                          <th style={{ padding: 6 }}>Low</th>
                          <th style={{ padding: 6 }}>Likely</th>
                          <th style={{ padding: 6 }}>High</th>
                        </tr>
                      </thead>
                      <tbody>
                        {tasks.map((t, i) => (
                          <tr key={i} style={{ borderBottom: "1px solid #1e293b" }}>
                            <td style={{ padding: 6 }}>{String(t.req_code)}</td>
                            <td style={{ padding: 6 }}>{String(t.task_name)}</td>
                            <td style={{ padding: 6 }}>{String(t.low_hours)}h</td>
                            <td style={{ padding: 6 }}>{String(t.likely_hours)}h</td>
                            <td style={{ padding: 6 }}>{String(t.high_hours)}h</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}

                  <details>
                    <summary style={{ cursor: "pointer", fontSize: 13, fontWeight: 600, color: "#60a5fa" }}>
                      View Client-Ready Proposal Markdown
                    </summary>
                    <pre style={{ marginTop: 10, padding: 12, borderRadius: 8, background: "#0f172a", whiteSpace: "pre-wrap", fontSize: 12, lineHeight: 1.5 }}>
                      {String(doc.proposal_markdown)}
                    </pre>
                  </details>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

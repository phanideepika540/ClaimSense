"""Generate architecture.svg. Pure stdlib. Edit coordinates here, rerun, re-render.

Render to PNG (Windows):  msedge --headless=new --window-size=1860,1120 --screenshot=architecture.png architecture.svg

Where this comes from (traceability):
  - CHARTER.md section 8, week 2 exit gate: "code/model boundary on the diagram". Blue boxes are
    deterministic code, orange boxes are model judgment.
  - architecture.md: the numbered arrows are its data flows 1-14 and the boxes its "Box by box" list.
  - problem-statement.md "The constraint": identity, access, dates and money stay in code.
  - CHARTER.md section 4: the three client systems drawn on the right.
"""
from pathlib import Path
from xml.sax.saxutils import escape

W, H = 1860, 1120
C = {
    "code_fill": "#E8F0FB", "code_stroke": "#2F6FB5", "code_text": "#173F6B",
    "model_fill": "#FDF0E3", "model_stroke": "#D9822B", "model_text": "#7A3E0A",
    "sys_fill": "#F2F3F5", "sys_stroke": "#7A8494", "text": "#1F2933", "muted": "#52606D",
    "arrow": "#33414F", "boundary": "#B42318",
}
out = []


def rect(x, y, w, h, fill, stroke, rx=8, dash=None, sw=1.5):
    """Append an SVG rounded rectangle (optionally dashed) to the drawing."""
    d = f' stroke-dasharray="{dash}"' if dash else ""
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d}/>')


def text(x, y, s, size=13, weight="normal", color=None, anchor="start", italic=False):
    """Append one line of XML-escaped SVG text."""
    st = ' font-style="italic"' if italic else ""
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color or C["text"]}" '
               f'text-anchor="{anchor}"{st}>{escape(s)}</text>')


KIND = {
    "code": ("#FFFFFF", C["code_stroke"], C["code_text"]),
    "model": ("#FFFFFF", C["model_stroke"], C["model_text"]),
    "sys": (C["sys_fill"], C["sys_stroke"], C["text"]),
    "store": ("#FFFFFF", C["sys_stroke"], C["text"]),
    "ext": ("#FFFFFF", C["text"], C["text"]),
}


def box(x, y, w, h, title, lines=(), kind="code", cols=None):
    """Draw a component box; `kind` picks the colour (code / model / client system / store / external),
    which is how the diagram shows the code/model boundary."""
    fill, stroke, tcol = KIND[kind]
    rect(x, y, w, h, fill, stroke, sw=1.6)
    text(x + 10, y + 20, title, 13.5, "bold", tcol)
    if cols:  # two columns of lines
        for c, col_lines in enumerate(cols):
            for i, ln in enumerate(col_lines):
                text(x + 10 + c * (w / 2), y + 38 + i * 16, ln, 12, color=C["muted"])
    for i, ln in enumerate(lines):
        text(x + 10, y + 38 + i * 16, ln, 12, color=C["muted"])


def badge(x, y, n):
    """Draw a numbered circle: the data-flow number that architecture.md describes."""
    out.append(f'<circle cx="{x}" cy="{y}" r="11" fill="{C["arrow"]}" stroke="#FFFFFF" stroke-width="1.5"/>')
    text(x, y + 4.5, str(n), 12, "bold", "#FFFFFF", "middle")


badges = []


def arrow(points, n=None, at=None, label=None, lpos=None, both=False, dash=None, size=11.5):
    """Draw a polyline arrow, optionally with a flow number (badges are drawn last, on top) and a label."""
    pts = " ".join(f"{x},{y}" for x, y in points)
    d = f' stroke-dasharray="{dash}"' if dash else ""
    ms = ' marker-start="url(#arr)"' if both else ""
    out.append(f'<polyline points="{pts}" fill="none" stroke="{C["arrow"]}" stroke-width="1.8"{d}{ms} marker-end="url(#arr)"/>')
    if n is not None:
        badges.append((at or points[0], n))
    if label:
        lx, ly = lpos
        for i, ln in enumerate(label.split("\n")):
            text(lx, ly + i * 14, ln, size, color=C["arrow"])


# ---------------------------------------------------------------- frame + legend
out.append(f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>')
text(30, 42, "ClaimSense AI: solution architecture (pilot)", 24, "bold")
text(30, 66, "Numbered arrows are data flows, described in architecture.md. "
     "Identity, access, dates and money stay in code; the model only reads, judges and cites.", 13.5, color=C["muted"])
LX = 1395
rect(LX, 12, 450, 76, "#FFFFFF", "#CBD2D9", rx=6)
rect(LX + 12, 22, 22, 13, "#FFFFFF", C["code_stroke"], rx=3, sw=2)
text(LX + 42, 33, "Deterministic code: identity, access, dates, money, checks", 12)
rect(LX + 12, 43, 22, 13, C["model_fill"], C["model_stroke"], rx=3, sw=2)
text(LX + 42, 54, "Model judgment: OpenAI Agents SDK, strict typed output", 12)
out.append(f'<line x1="{LX + 12}" y1="{71}" x2="{LX + 34}" y2="{71}" stroke="{C["boundary"]}" stroke-width="2.4" stroke-dasharray="6 3"/>')
text(LX + 42, 75, "Code / model boundary (crossed only by typed data)", 12)

# AWS account boundary
rect(262, 96, 1585, 984, "none", "#E07B00", rx=10, dash="8 5", sw=1.6)
text(278, 116, "AWS account (participant-owned)", 12.5, "bold", "#B35C00")

# ---------------------------------------------------------------- outside AWS
box(24, 190, 220, 84, "Adjusters, Claims Mgr, SIU", ["alice, bob, carol, david, eve", "+ claims_manager, siu roles"], "ext")
box(24, 560, 220, 104, "OpenAI API (subprocessor)", ["called by agents only, HTTPS", "no training on API data", "SDK trace export disabled;", "spans go to CloudWatch"], "ext")
box(24, 930, 220, 84, "GitHub Actions (CI)", ["unit tests + eval gate", "gate fails -> no image push"], "ext")

# ---------------------------------------------------------------- AWS left column
box(290, 180, 180, 160, "Web UI", ["adjuster console", "S3 + CloudFront", "", "every field shows its", "source: deterministic", "or model_judgment"], "sys")
box(290, 380, 180, 84, "Amazon Cognito", ["user pool, JWT", "roles in token claims"], "sys")
box(290, 940, 180, 70, "Amazon ECR", ["images tagged by commit"], "sys")

# ---------------------------------------------------------------- ClaimSense API container
AX, AY, AW, AH = 610, 128, 600, 900
L, R = AX + 24, AX + AW - 24          # inner left / right edges for boxes
rect(AX, AY, AW, AH, "#FAFBFC", "#3E4C59", rx=10, sw=1.8)
text(AX + 14, AY + 22, "ClaimSense API: ECS Fargate container (Python)", 14.5, "bold")
text(AX + 14, AY + 40, "orchestration is code: a fixed sequence, so the model never chooses which checks run", 12, color=C["muted"], italic=True)

# blue zone 1
rect(AX + 12, AY + 52, AW - 24, 330, C["code_fill"], C["code_stroke"], rx=8, sw=1.4)
text(L, AY + 72, "DETERMINISTIC CODE: before any model call", 12.5, "bold", C["code_text"])
box(L, AY + 84, 270, 76, "Auth middleware", ["verifies Cognito JWT on EVERY route", "no or bad token -> 401"])
box(L + 290, AY + 84, R - L - 290, 76, "Access-boundary client", ["typed adapters (contracts)", "forwards the user's own token"])
box(L, AY + 178, 222, 190, "Clause search tool", ["code, invoked by the", "coverage agent", "BM25 over clauses.jsonl", "  (S3, versioned)", "returns clause IDs + text", "logs every retrieved ID", "  for the output guard"])
box(L + 242, AY + 178, R - L - 242, 190, "Dossier builder", [
    "in-term from policy dates", "  (policy_status ignored)", "peril -> coverage match",
    "deductible, repair/ACV ratio, net", "linked claims on the same VIN",
    "OCR-completed docs = citable", "evidence gaps listed", "-> FROZEN, read-only dossier"])

# orange zone
by1 = AY + 398
rect(AX + 12, by1 + 10, AW - 24, 246, C["model_fill"], C["model_stroke"], rx=8, sw=1.4)
box(L, by1 + 42, 270, 66, "Coverage agent", ["reads clause wording; cites only", "clause IDs it retrieved"], "model")
box(L + 290, by1 + 42, R - L - 290, 66, "Fraud & consistency agent", ["narrative vs documents vs history", "FLAG needs >= 2 cited items"], "model")
box(L, by1 + 122, 270, 66, "Severity agent", ["total-loss review, injury exposure", "(ratio is given by the dossier)"], "model")
box(L + 290, by1 + 122, R - L - 290, 66, "Decision drafter", ["APPROVE / FLAG / ROUTE / DENY", "+ reasoning + citations"], "model")
text(L, by1 + 214, "MODEL JUDGMENT: OpenAI Agents SDK, strict typed outputs", 12.5, "bold", C["model_text"])
text(L, by1 + 231, "Document text is untrusted data; the fraud score is an input.", 11.5, color=C["model_text"], italic=True)

# blue zone 2
by2 = by1 + 268
rect(AX + 12, by2 + 10, AW - 24, AY + AH - by2 - 22, C["code_fill"], C["code_stroke"], rx=8, sw=1.4)
text(L, by2 + 30, "DETERMINISTIC CODE: after the model", 12.5, "bold", C["code_text"])
box(L, by2 + 42, R - L, 92, "Output guard (nothing the model returns is trusted until this passes)", cols=[
    ["citations = retrieved clause IDs or", "  OCR-completed, entitled documents", "figures must equal the dossier"],
    ["precedence DENY > FLAG > ROUTE > APPROVE", "label each field: deterministic | model", "fail -> deterministic_fallback ROUTE"]])
box(L, by2 + 146, 270, 62, "Audit + telemetry emitter", ["request ID, latency, verdict_source"])
box(L + 290, by2 + 146, R - L - 290, 62, "Recommendation writer", ["idempotent; never writes claim_status"])

# boundary lines (drawn after zones, labels on top later)
for yb in (by1, by2):
    out.append(f'<line x1="{AX + 6}" y1="{yb}" x2="{AX + AW - 6}" y2="{yb}" stroke="{C["boundary"]}" stroke-width="2.6" stroke-dasharray="10 5"/>')

# ---------------------------------------------------------------- data access boundary + client systems
DX, DY, DW, DH = 1340, 128, 230, 410
rect(DX, DY, DW, DH, "#FFFFFF", C["code_stroke"], rx=10, sw=2)
text(DX + 12, DY + 22, "Data access boundary", 14.5, "bold", C["code_text"])
text(DX + 12, DY + 40, "ECS Fargate container (code)", 12, color=C["muted"])
das = [("verifies token on every route", 0), ("", 0), ("ENTITLEMENT, IN CODE:", 2), ("user == assigned_adjuster", 1),
       ("or role claims_manager / siu", 1), ("", 0), ("refusal: 403, NO claim fields;", 0), ("no agent ever runs", 0), ("", 0),
       ("audits every call,", 0), ("granted or denied", 0), ("", 0), ("read-only, except ONE write:", 0),
       ("POST recommendation", 0), ("(idempotent)", 0), ("", 0), ("strict typed contracts;", 0), ("unknown fields rejected", 0)]
for i, (ln, s) in enumerate(das):
    text(DX + 12, DY + 64 + i * 17, ln, 12, "bold" if s == 2 else "normal", C["code_text"] if s else C["muted"])

SX = 1600
rect(SX, 128, 230, 410, C["sys_fill"], C["sys_stroke"], rx=10, sw=1.6)
text(SX + 12, 150, "Client systems", 14.5, "bold")
text(SX + 12, 168, "synthetic mocks in the pilot", 12, color=C["muted"], italic=True)
box(SX + 12, 184, 206, 96, "Claims management", ["GET /claims/{id}", "GET /claims?vin= (summary)", "POST .../recommendations"], "store")
box(SX + 12, 294, 206, 76, "Policy administration", ["GET /policies/{id}", "read-only"], "store")
box(SX + 12, 384, 206, 96, "Document store", ["GET /claims/{id}/documents", "GET /documents/{id}", "text only if OCR Completed"], "store")
text(SX + 12, 506, "fixtures + authored document", 11.5, color=C["muted"], italic=True)
text(SX + 12, 521, "bodies, served from S3", 11.5, color=C["muted"], italic=True)

# ---------------------------------------------------------------- stores
SW = 490
box(1340, 580, SW, 78, "DynamoDB", ["audit_log: append-only (IAM denies update and delete)",
                                     "reviews: adjuster confirm / override + reason code"], "store")
box(1340, 676, SW, 62, "S3 (versioned)", ["synthetic fixtures, document bodies, clause corpus"], "store")
box(1340, 756, SW, 46, "Secrets Manager", ["OpenAI API key, read at runtime; never in code or prompts"], "store")
box(1340, 820, SW, 78, "CloudWatch", ["logs, metrics, dashboard: error rate, call volume, p95 latency",
                                       "alarm: p95 > 120 s or 5xx rate > 2% for 5 min"], "store")
box(1340, 916, SW, 74, "Eval artefacts (S3)", ["evals/v1 (20) -> v2 (150), frozen by git tag",
                                                "CI eval report for every commit"], "store")

# ---------------------------------------------------------------- arrows
arrow([(244, 232), (290, 232)], 1, (267, 232))
text(246, 218, "sign in", 11.5, color=C["arrow"])
arrow([(380, 340), (380, 380)], None, both=True, label="JWT", lpos=(388, 364))
arrow([(470, 228), (L, 228)], 2, (590, 228), label="assess claim\n+ Bearer JWT", lpos=(478, 200))
arrow([(470, 272), (L, 272)], 12, (590, 272), label="confirm or\noverride\n+ reason", lpos=(478, 290))
arrow([(L, by2 + 88), (580, by2 + 88), (580, 330), (470, 330)], 11, (580, 520),
      label="labelled\nresponse +\nverdict_source;\nrefusal = no\nclaim data", lpos=(486, 545))
arrow([(R, AY + 120), (DX, AY + 120)], 3, (1325, AY + 120), label="reads, as\nthe user", lpos=(1218, AY + 94))
arrow([(DX + DW, 300), (SX + 12, 300)], 4, (1585, 300), both=True)
arrow([(DX, 400), (R, 400)], 5, (1325, 400), label="typed records,\nor 403: stop", lpos=(1218, 368))
arrow([(1030, AY + 368), (1030, by1 + 42)], 6, (1030, AY + 380), label="dossier,\nread-only", lpos=(1040, by1 + 22), size=11)
arrow([(735, AY + 368), (735, by1 + 42)], 8, (735, AY + 380), both=True)
arrow([(AX + 12, 612), (244, 612)], 7, (285, 612), both=True, label="model calls (HTTPS)", lpos=(300, 602))
arrow([(1100, by1 + 188), (1100, by2 + 42)], 9, (1100, by1 + 200), label="typed findings", lpos=(1110, by1 + 236), size=11)
arrow([(1100, by2 + 134), (1100, by2 + 146)], None)
arrow([(R, by2 + 177), (1225, by2 + 177), (1225, 500), (DX, 500)], 10, (1225, 760),
      label="POST\nrecommendation\n+ Idempotency-\nKey header", lpos=(1233, 790), size=11)
arrow([(760, by2 + 208), (760, 1045), (1328, 1045), (1328, 620), (1340, 620)], 13, (1328, 1010))
arrow([(1328, 860), (1340, 860)], None)
text(800, 1063, "audit records (every call), logs, metrics, traces", 11.5, color=C["arrow"])
arrow([(DX + 115, DY + DH), (DX + 115, 580)], None, label="audit: every call", lpos=(DX + 124, 564))
arrow([(244, 975), (290, 975)], 14, (267, 975))
text(30, 1032, "image pushed only if the eval gate passes", 11.5, color=C["arrow"])
arrow([(470, 975), (AX, 975)], None, label="deploy", lpos=(520, 966))

# boundary labels on top
for yb in (by1, by2):
    rect(800, yb - 9, 190, 18, "#FFFFFF", "none", rx=3)
    text(895, yb + 4.5, "CODE / MODEL BOUNDARY", 12, "bold", C["boundary"], "middle")

for (x, y), n in badges:
    badge(x, y, n)

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
       f'font-family="Segoe UI, Arial, sans-serif">'
       '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
       f'<path d="M0,0 L10,5 L0,10 z" fill="{C["arrow"]}"/></marker></defs>' + "".join(out) + "</svg>")
Path(__file__).with_name("architecture.svg").write_text(svg, encoding="utf-8")
print("wrote architecture.svg")

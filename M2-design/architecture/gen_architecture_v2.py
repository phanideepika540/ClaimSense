"""Generate architecture-v2.svg: ClaimSense as built in M4 (v1, architecture.svg, is the M2 design).
Pure stdlib. Edit coordinates here, rerun, re-render.

Render to PNG (Windows):
  msedge --headless=new --window-size=1860,1250 --screenshot=architecture-v2.png architecture-v2.svg

Where this comes from (traceability):
  - architecture-v2.md: the numbered arrows are its data flows 1-16; "Changes from v1" lists what moved and why.
  - infra/claimsense_infra/app_stack.py and auth_stack.py: every AWS box is a resource in those CDK stacks.
  - DECISIONS.md 2026-12-21 (one audit trail), 2026-12-22 (Cognito access tokens), 2026-12-23 (AWS pilot layout).
  - Colours as in v1: blue = deterministic code, orange = model judgment. Every box is built (M4).
"""
from pathlib import Path
from xml.sax.saxutils import escape

W, H = 1860, 1250
C = {
    "code_fill": "#E8F0FB", "code_stroke": "#2F6FB5", "code_text": "#173F6B",
    "model_fill": "#FDF0E3", "model_stroke": "#D9822B", "model_text": "#7A3E0A",
    "sys_fill": "#F2F3F5", "sys_stroke": "#7A8494", "text": "#1F2933", "muted": "#52606D",
    "arrow": "#33414F", "boundary": "#B42318", "vpc": "#2E7D32", "aws": "#E07B00",
}
out = []


def rect(x, y, w, h, fill, stroke, rx=8, dash=None, sw=1.5):
    """Append an SVG rounded rectangle (optionally dashed) to the drawing."""
    d = f' stroke-dasharray="{dash}"' if dash else ""
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" '
               f'stroke-width="{sw}"{d}/>')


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


def box(x, y, w, h, title, lines=(), kind="code", cols=None, planned=False):
    """Draw a component box; `kind` picks the colour, `planned` draws it dashed (not built yet)."""
    fill, stroke, tcol = KIND[kind]
    rect(x, y, w, h, fill, stroke, sw=1.6, dash="6 4" if planned else None)
    text(x + 10, y + 20, title, 13.5, "bold", tcol)
    if cols:
        for c, col_lines in enumerate(cols):
            for i, ln in enumerate(col_lines):
                text(x + 10 + c * (w / 2), y + 38 + i * 16, ln, 12, color=C["muted"])
    for i, ln in enumerate(lines):
        text(x + 10, y + 38 + i * 16, ln, 12, color=C["muted"])


badges = []


def badge(x, y, n):
    """Draw a numbered circle: the data-flow number that architecture-v2.md describes."""
    out.append(f'<circle cx="{x}" cy="{y}" r="11" fill="{C["arrow"]}" stroke="#FFFFFF" stroke-width="1.5"/>')
    text(x, y + 4.5, str(n), 12, "bold", "#FFFFFF", "middle")


def arrow(points, n=None, at=None, label=None, lpos=None, both=False, dash=None, size=11.5, sw=1.8):
    """Draw a polyline arrow, optionally with a flow number (badges are drawn last, on top) and a label."""
    pts = " ".join(f"{x},{y}" for x, y in points)
    d = f' stroke-dasharray="{dash}"' if dash else ""
    ms = ' marker-start="url(#arr)"' if both else ""
    out.append(f'<polyline points="{pts}" fill="none" stroke="{C["arrow"]}" stroke-width="{sw}"{d}{ms} '
               f'marker-end="url(#arr)"/>')
    if n is not None:
        badges.append((at or points[0], n))
    if label:
        lx, ly = lpos
        for i, ln in enumerate(label.split("\n")):
            text(lx, ly + i * 14, ln, size, color=C["arrow"])


# ---------------------------------------------------------------- frame + legend
out.append(f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>')
text(30, 42, "ClaimSense AI: solution architecture v2 (as built, M4)", 24, "bold")
text(30, 66, "Numbered arrows are data flows, described in architecture-v2.md, which also lists what changed from v1 "
     "(M2 design). Identity, access, dates and money stay in code.", 13.5, color=C["muted"])
LX = 1395
rect(LX, 8, 450, 92, "#FFFFFF", "#CBD2D9", rx=6)
rect(LX + 12, 18, 22, 13, "#FFFFFF", C["code_stroke"], rx=3, sw=2)
text(LX + 42, 29, "Deterministic code: identity, access, dates, money, checks", 12)
rect(LX + 12, 39, 22, 13, C["model_fill"], C["model_stroke"], rx=3, sw=2)
text(LX + 42, 50, "Model judgment: OpenAI Agents SDK, strict typed output", 12)
out.append(f'<line x1="{LX + 12}" y1="67" x2="{LX + 34}" y2="67" stroke="{C["boundary"]}" stroke-width="2.4" '
           f'stroke-dasharray="6 3"/>')
text(LX + 42, 71, "Code / model boundary (crossed only by typed data)", 12)
rect(LX + 12, 80, 22, 13, "#FFFFFF", C["sys_stroke"], rx=3, sw=1.6, dash="4 3")
text(LX + 42, 91, "Dashed outline: AWS account, VPC, subnets (all boxes built)", 12)

# AWS account
rect(262, 106, 1585, H - 122, "none", C["aws"], rx=10, dash="8 5", sw=1.6)
text(278, 125, "AWS account, us-east-1 (participant-owned). CDK stacks: ClaimSenseAuth, ClaimSenseApp, ClaimSenseCi",
     12.5, "bold", "#B35C00")

# ---------------------------------------------------------------- outside AWS
box(24, 170, 220, 84, "Adjusters, Claims Mgr, SIU", ["browser: alice, bob, carol, ...", "+ claims_manager, siu"], "ext")
box(24, 660, 220, 104, "OpenAI API (subprocessor)", ["called by the agents only", "HTTPS, outbound from the task", "no training on API data",
                                                       "SDK trace export disabled"], "ext")
box(24, 1010, 220, 84, "AWS CloudShell (deploy)", ["cdk deploy ClaimSenseApp", "-c image_tag=<sha>: gated image"], "ext")
box(24, 1130, 220, 84, "GitHub Actions (CI)", ["tests + eval gate, then push", "claimsense:<sha> (OIDC, main)"], "ext")

# ---------------------------------------------------------------- AWS edge + identity (outside the VPC)
box(290, 150, 190, 120, "Amazon CloudFront", ["https://<id>.cloudfront.net", "HTTPS only, nothing cached",
                                               "forwards Authorization", "waits max 60 s for origin"], "sys")
box(290, 320, 190, 150, "Amazon Cognito", ["user pool (CDK)", "hosted login + PKCE", "ACCESS tokens only", "groups -> roles",
                                            "2 app clients: local, AWS", "MFA off (synthetic pilot)"], "sys")
text(290, 486, "every service checks tokens with", 11, color=C["muted"], italic=True)
text(290, 500, "the pool's public keys (JWKS)", 11, color=C["muted"], italic=True)
box(290, 520, 190, 110, "Secrets Manager", ["OpenAI key -> claimsense", "pilot user passwords", "(a Lambda sets them",
                                             "in Cognito at deploy)"], "store")
box(290, 1015, 190, 70, "Amazon ECR", ["repo claimsense: gated", "images, immutable tags"], "sys")

# ---------------------------------------------------------------- VPC
VX, VY, VW, VH = 508, 134, 1326, 856
rect(VX, VY, VW, VH, "none", C["vpc"], rx=10, dash="7 4", sw=1.6)
text(VX + 14, VY + 18, "VPC, 2 AZs  ·  no NAT gateway  ·  security groups stand in for compose's two networks",
     12.5, "bold", C["vpc"])

rect(528, 170, 184, 196, "#F6FBF6", C["vpc"], rx=8, dash="4 3", sw=1.2)
text(538, 188, "PRIVATE SUBNETS", 11.5, "bold", C["vpc"])
box(540, 198, 160, 156, "Internal ALB", ["no public address", "SG: CloudFront's", "prefix list only, :80",
                                         "health check /health", "idle timeout 120 s"], "sys")
box(528, 400, 184, 132, "Public subnets", ["Fargate tasks get public", "IPs for OUTBOUND calls", "(OpenAI, Cognito keys,",
                                            "ECR, DynamoDB) only;", "no SG admits the internet"], "sys")
box(528, 590, 184, 92, "Cloud Map DNS", ["claimsense.local:", "boundary :8200", "client-systems :8101-3"], "sys")

# ---------------------------------------------------------------- claimsense service
CX, CY, CW, CH = 730, 166, 550, 810
L, R = CX + 20, CX + CW - 20
rect(CX, CY, CW, CH, "#FAFBFC", "#3E4C59", rx=10, sw=1.8)
text(CX + 14, CY + 22, "claimsense: ECS Fargate service (Python)", 14.5, "bold")
text(CX + 14, CY + 40, "SG: only the ALB, :8000  ·  serves the console page itself  ·  fixed sequence", 12,
     color=C["muted"], italic=True)

rect(CX + 10, CY + 52, CW - 20, 292, C["code_fill"], C["code_stroke"], rx=8, sw=1.4)
text(L, CY + 72, "DETERMINISTIC CODE: before any model call", 12.5, "bold", C["code_text"])
box(L, CY + 84, 250, 76, "Auth middleware", ["Cognito ACCESS token, EVERY route", "dev tokens refused; none -> 401"])
box(L + 266, CY + 84, R - L - 266, 76, "Boundary client", ["same methods over HTTP", "forwards the user's own token"])
box(L, CY + 176, 210, 156, "Clause search tool", ["code, used by the", "coverage agent", "BM25 over clauses.jsonl",
                                                  "(in the image)", "logs every retrieved ID", "for the output guard"])
box(L + 226, CY + 176, R - L - 226, 156, "Dossier builder", ["in-term from policy dates", "peril -> coverage, deductible",
                                                            "ratio, net, linked claims (VIN)", "red flags, evidence gaps",
                                                            "OCR-completed docs = citable", "-> FROZEN, read-only dossier"])

by1 = CY + 356
rect(CX + 10, by1 + 10, CW - 20, 226, C["model_fill"], C["model_stroke"], rx=8, sw=1.4)
box(L, by1 + 30, 250, 62, "Coverage agent", ["reads clause wording; cites only", "clause IDs it retrieved"], "model")
box(L + 266, by1 + 30, R - L - 266, 62, "Fraud & consistency agent", ["narrative vs documents vs history",
                                                                     "FLAG needs >= 2 cited items"], "model")
box(L, by1 + 104, 250, 62, "Severity agent", ["total-loss review, injury exposure", "(ratio comes from the dossier)"], "model")
box(L + 266, by1 + 104, R - L - 266, 62, "Decision drafter", ["APPROVE / FLAG / ROUTE / DENY", "+ reasoning + citations"],
    "model")
text(L, by1 + 194, "MODEL JUDGMENT: OpenAI Agents SDK, strict typed outputs", 12.5, "bold", C["model_text"])
text(L, by1 + 212, "Runs capped at 50 s (CloudFront waits 60 s); timeout -> fallback ROUTE", 11.5,
     color=C["model_text"], italic=True)

by2 = by1 + 246
rect(CX + 10, by2 + 10, CW - 20, CY + CH - by2 - 20, C["code_fill"], C["code_stroke"], rx=8, sw=1.4)
text(L, by2 + 30, "DETERMINISTIC CODE: after the model", 12.5, "bold", C["code_text"])
box(L, by2 + 42, R - L, 76, "Output guard (nothing the model returns is trusted until this passes)", cols=[
    ["citations = retrieved clauses or", "OCR-completed, entitled documents", "figures must equal the dossier"],
    ["DENY > FLAG > ROUTE > APPROVE", "label: deterministic | model", "fail -> deterministic_fallback ROUTE"]])
box(L, by2 + 126, 250, 46, "Recommendation writer", ["idempotent; via the boundary"])
box(L + 266, by2 + 126, R - L - 266, 46, "Adjuster decisions (R9-R12)", ["confirm / override, via the boundary"])

for yb in (by1, by2):
    out.append(f'<line x1="{CX + 6}" y1="{yb}" x2="{CX + CW - 6}" y2="{yb}" stroke="{C["boundary"]}" '
               f'stroke-width="2.6" stroke-dasharray="10 5"/>')

# ---------------------------------------------------------------- boundary service
BX, BY, BW, BH = 1300, 166, 240, 470
rect(BX, BY, BW, BH, "#FFFFFF", C["code_stroke"], rx=10, sw=2)
text(BX + 12, BY + 22, "Data access boundary", 14.5, "bold", C["code_text"])
text(BX + 12, BY + 40, "ECS Fargate service (code)", 12, color=C["muted"])
text(BX + 12, BY + 56, "SG: only claimsense, :8200", 12, color=C["muted"])
das = [("re-verifies the token, every route", 0), ("", 0), ("ENTITLEMENT, IN CODE:", 2), ("user == assigned_adjuster", 1),
       ("or claims_manager / siu", 1), ("", 0), ("refusal: 403, NO claim fields;", 0), ("no agent ever runs", 0), ("", 0),
       ("audits every call to DynamoDB", 0), ("(the app's assess_claim rows", 0), ("too, via POST /v1/audit)", 0), ("", 0),
       ("holds the ONLY client-system", 0), ("URLs and the audit table", 0), ("", 0), ("strict typed contracts;", 0),
       ("unknown fields rejected", 0)]
for i, (ln, s) in enumerate(das):
    text(BX + 12, BY + 82 + i * 20, ln, 12, "bold" if s == 2 else "normal", C["code_text"] if s else C["muted"])

# ---------------------------------------------------------------- client systems service
SX, SY = 1570, 166
rect(SX, SY, 250, 470, C["sys_fill"], C["sys_stroke"], rx=10, sw=1.6)
text(SX + 12, SY + 22, "Client systems", 14.5, "bold")
text(SX + 12, SY + 40, "synthetic mocks: one Fargate service", 12, color=C["muted"], italic=True)
text(SX + 12, SY + 56, "SG: only the boundary, :8101-8103", 12, color=C["muted"])
box(SX + 12, SY + 70, 226, 112, "Claims management", ["GET claim, by VIN, by adjuster", "POST recommendations (R1-R8)",
                                                       "POST decisions (R9-R12)", "never changes claim_status"], "store")
box(SX + 12, SY + 194, 226, 72, "Policy administration", ["GET /policies/{id}", "read-only"], "store")
box(SX + 12, SY + 278, 226, 76, "Document store", ["GET documents + text", "text only if OCR Completed"], "store")
for i, ln in enumerate(["fixtures + document bodies are in", "the image; writes are kept on the",
                        "task's disk (lost on restart)"]):
    text(SX + 12, SY + 384 + i * 16, ln, 11.5, color=C["muted"], italic=True)

# ---------------------------------------------------------------- stores (outside the VPC)
box(1300, 1010, 520, 96, "DynamoDB: audit table", ["partition request_id; sort <time>#<seq>#<id>; index by_claim",
                                                    "boundary may PutItem + Query only; a put never overwrites",
                                                    "point-in-time recovery; kept if the stack is destroyed"], "store")
box(1300, 1122, 250, 84, "CloudWatch Logs + metrics", ["all three services, 2 weeks", "+ 1 metric line per assessment"], "store")
box(1570, 1122, 250, 84, "CloudWatch dashboard + alarms", ["p95 > 45 s, 5xx > 2%, fallbacks", "> 5%/h, app down -> SNS"],
    "store")

# ---------------------------------------------------------------- arrows
arrow([(244, 212), (290, 212)], 1, (267, 212), both=True)
text(246, 198, "HTTPS", 11.5, color=C["arrow"])
arrow([(134, 254), (134, 395), (290, 395)], 2, (134, 320), both=True, label="sign in;\naccess token", lpos=(142, 352))
arrow([(480, 260), (540, 260)], 3, (510, 260), both=True)
text(483, 246, "VPC origin", 11, color=C["arrow"])
arrow([(700, 276), (L, 276)], 4, (725, 276), both=True)
arrow([(R, CY + 122), (BX, CY + 122)], 5, (1280, CY + 122))
arrow([(BX + BW, 330), (SX + 12, 330)], 6, (1555, 330), both=True)
arrow([(BX, 420), (R, 420)], 7, (1280, 420))
arrow([(1050, CY + 332), (1050, by1 + 30)], 8, (1050, by1 - 12))
arrow([(845, CY + 332), (845, by1 + 30)], 10, (845, by1 - 12), both=True)
arrow([(CX + 10, 720), (244, 720)], 9, (500, 720), both=True, label="model calls (HTTPS, outbound)", lpos=(290, 710))
arrow([(1200, by1 + 166), (1200, by2 + 42)], 11, (1200, by1 + 200))
arrow([(R, by2 + 149), (1290, by2 + 149), (1290, 560), (BX, 560)], 12, (1290, 760))
for i, ln in enumerate(["12: recommendation +", "decision writes, as", "the user (idempotent)"]):
    text(BX + 6, 668 + i * 14, ln, 11.5, color=C["arrow"])
arrow([(1500, BY + BH), (1500, 1010)], 13, (1500, 960), label="audit: every call,\ngranted or denied",
      lpos=(1510, 900))
arrow([(1000, CY + CH), (1000, 1164), (1300, 1164)], 14, (1000, 1080), label="logs + metrics",
      lpos=(1010, 1152))
arrow([(244, 1050), (290, 1050)], 15, (267, 1050))
arrow([(480, 1050), (600, 1050), (600, VY + VH)], None, label="tasks pull the image", lpos=(488, 1074))
arrow([(244, 1172), (385, 1172), (385, 1085)], 16, (300, 1172))
arrow([(480, 575), (CX, 575)], None, dash="4 3", sw=1.3, label="OpenAI key", lpos=(486, 567), size=11)

for yb in (by1, by2):
    rect(CX + 170, yb - 9, 190, 18, "#FFFFFF", "none", rx=3)
    text(CX + 265, yb + 4.5, "CODE / MODEL BOUNDARY", 12, "bold", C["boundary"], "middle")

for (x, y), n in badges:
    badge(x, y, n)

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
       f'font-family="Segoe UI, Arial, sans-serif">'
       '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
       'orient="auto-start-reverse">'
       f'<path d="M0,0 L10,5 L0,10 z" fill="{C["arrow"]}"/></marker></defs>' + "".join(out) + "</svg>")
Path(__file__).with_name("architecture-v2.svg").write_text(svg, encoding="utf-8")
print("wrote architecture-v2.svg")

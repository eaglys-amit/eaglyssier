"""The lifecycle document set a new project is planned from.

Order is the drafting order: each document builds on the ones it depends on
(BRD → PRD → SRS → SDD; RFP from BRD+PRD; UAT plan from PRD+SRS).

Every requirement-bearing document numbers its items with its own prefix
(BR-, US-/PR-, FR-/NFR-, UAT-), written as bold keys at the start of a list
item (`- **FR-001**: …`). Keeping prefixes distinct per document means keys
never collide across documents, and the spec extractor recognises them as the
document's own numbering, so they stay stable from one approved version to the
next.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DocTemplate:
    kind: str
    title: str
    purpose: str
    depends_on: tuple[str, ...]
    key_rules: str
    guidance: str
    outline: str


TEMPLATES: tuple[DocTemplate, ...] = (
    DocTemplate(
        kind="brd",
        title="Business Requirements Document (BRD)",
        purpose="Why the project exists: the business problem, goals, scope and success measures.",
        depends_on=(),
        key_rules="Number business requirements as - **BR-001**: The business needs …",
        guidance=(
            "Write for business stakeholders. State the problem and opportunity, measurable "
            "goals (with target numbers and dates where the brief gives them), stakeholders, "
            "in-scope and out-of-scope items, business requirements, constraints, assumptions, "
            "and the business risks of doing or not doing the project."
        ),
        outline="""# Business Requirements Document (BRD)

## 1. Executive summary
_What the project is and why it matters, in one paragraph._

## 2. Business problem and opportunity

## 3. Goals and success metrics
| Goal | Metric | Target | By when |
|---|---|---|---|

## 4. Stakeholders
| Stakeholder | Interest | Role in the project |
|---|---|---|

## 5. Scope
### In scope
### Out of scope

## 6. Business requirements
- **BR-001**: _The business needs …_

## 7. Constraints and assumptions

## 8. Business risks
""",
    ),
    DocTemplate(
        kind="prd",
        title="Product Requirements Document (PRD)",
        purpose="What the product must do for its users: personas, user stories and product requirements.",
        depends_on=("brd",),
        key_rules=(
            "Write user stories as a heading ### US-001 - <title> (Priority: P1/P2/P3) followed "
            "by the story and an **Acceptance criteria** numbered list of Given/When/Then lines. "
            "Number other product requirements as - **PR-001**: The product must …"
        ),
        guidance=(
            "Turn the business requirements into product terms: target users and personas, the "
            "user journeys, user stories with Given/When/Then acceptance criteria, product "
            "requirements, release scope (MVP vs later) and how success will be measured. Note "
            "which BR- keys each story serves."
        ),
        outline="""# Product Requirements Document (PRD)

## 1. Overview and objectives
_Which business requirements (BR-) this product addresses._

## 2. Target users and personas

## 3. User journeys

## 4. User stories
### US-001 - _Story title_ (Priority: P1)
As a _user_, I want _capability_, so that _benefit_.

**Acceptance criteria**:
1. **Given** _context_, **When** _action_, **Then** _outcome_

## 5. Product requirements
- **PR-001**: _The product must …_

## 6. Release scope
| Release | Includes | Excludes |
|---|---|---|

## 7. Success metrics

## 8. Open questions
""",
    ),
    DocTemplate(
        kind="srs",
        title="Software Requirements Specification (SRS)",
        purpose="The testable functional and non-functional requirements engineers build against.",
        depends_on=("prd",),
        key_rules=(
            "Number functional requirements as - **FR-001**: The system MUST … and "
            "non-functional ones as - **NFR-001**: … Use MUST / SHOULD / MAY for priority. "
            "Under each, give an acceptance criterion where it adds precision, and cite the "
            "US-/PR- keys it implements in parentheses."
        ),
        guidance=(
            "Make every requirement specific and testable — inputs, outputs, rules, limits. "
            "Cover functional requirements per feature area, data requirements, external "
            "interfaces, and non-functional requirements (performance with numbers, security, "
            "availability, accessibility, compliance). Trace each requirement to the PRD."
        ),
        outline="""# Software Requirements Specification (SRS)

## 1. Introduction
### Purpose
### Definitions

## 2. Overall description
### System context
### User classes
### Operating environment

## 3. Functional requirements
### 3.1 _Feature area_
- **FR-001**: The system MUST _…_ (implements US-001)

## 4. Data requirements

## 5. External interfaces

## 6. Non-functional requirements
- **NFR-001**: _p95 response time under … ms at … requests/second._

## 7. Traceability
| Requirement | Implements |
|---|---|
""",
    ),
    DocTemplate(
        kind="sdd",
        title="Software Design Document (SDD)",
        purpose="How the system will be built: architecture, components, data and interfaces.",
        depends_on=("srs",),
        key_rules="Reference the FR-/NFR- keys each component or decision satisfies.",
        guidance=(
            "Describe the architecture (with a Mermaid component diagram), each component's "
            "responsibility and interfaces, the data model (a Mermaid ER diagram where useful), "
            "key flows (sequence diagrams), technology choices with the reason for each, how the "
            "non-functional requirements are met, deployment, and design risks."
        ),
        outline="""# Software Design Document (SDD)

## 1. Architecture overview
```mermaid
flowchart LR
  A["Client"] --> B["API"]
```

## 2. Components
| Component | Responsibility | Interfaces | Satisfies |
|---|---|---|---|

## 3. Data model

## 4. Key flows

## 5. Technology choices
| Area | Choice | Why |
|---|---|---|

## 6. Meeting the non-functional requirements

## 7. Deployment and operations

## 8. Design risks and open decisions
""",
    ),
    DocTemplate(
        kind="rfp",
        title="Request for Proposal (RFP)",
        purpose="What a vendor would be asked to deliver, by when, and how proposals are judged.",
        depends_on=("brd", "prd"),
        key_rules="Reference the BR-/US- keys each requested deliverable covers.",
        guidance=(
            "Write it as it would go to vendors: background, scope of work, required "
            "deliverables, timeline and milestones, technical and commercial requirements, "
            "proposal format, evaluation criteria with weights, and terms."
        ),
        outline="""# Request for Proposal (RFP)

## 1. Background

## 2. Scope of work

## 3. Deliverables
| Deliverable | Description | Covers |
|---|---|---|

## 4. Timeline and milestones

## 5. Requirements for the vendor

## 6. Proposal format and submission

## 7. Evaluation criteria
| Criterion | Weight |
|---|---|

## 8. Terms and conditions
""",
    ),
    DocTemplate(
        kind="uat",
        title="User Acceptance Test Plan (UAT)",
        purpose="How users will confirm the product meets its requirements before release.",
        depends_on=("prd", "srs"),
        key_rules=(
            "Number test cases as - **UAT-001**: <title> (verifies US-001, FR-003) followed by "
            "steps and the expected result."
        ),
        guidance=(
            "Define scope, entry and exit criteria, roles, environment and test data, then the "
            "test cases — each citing the US-/FR-/NFR- keys it verifies, so every user story "
            "and functional requirement is covered by at least one case — and how defects "
            "and sign-off are handled."
        ),
        outline="""# User Acceptance Test Plan (UAT)

## 1. Scope and objectives

## 2. Entry and exit criteria

## 3. Roles and responsibilities

## 4. Environment and test data

## 5. Test cases
- **UAT-001**: _Title_ (verifies US-001)
  1. _Step_
  - Expected: _result_

## 6. Coverage
| Requirement | Test cases |
|---|---|

## 7. Defect handling and sign-off
""",
    ),
)

BY_KIND = {t.kind: t for t in TEMPLATES}
KINDS = tuple(t.kind for t in TEMPLATES)
# Documents whose approved versions become tracked specs (requirements).
SPEC_KINDS = ("brd", "prd", "srs")

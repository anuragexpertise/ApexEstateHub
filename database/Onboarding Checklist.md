 **Documents required to onboard a new society** through its 7-stage onboarding process:

---

### **Stage 1: Registration**
| Document | Purpose | Storage |
|----------|---------|---------|
| **Society Registration Certificate** | Legal proof of society existence | `societies.registration_certificate_file` + SHA-256 hash in `registration_certificate_hash` |
| **PAN Card** | Tax identification | `societies.PAN_number` |
| **TAN Number** (if applicable) | TDS deduction authority | `societies.TAN_number` |
| **GSTIN** (if applicable) | GST registration | `societies.gstin` |
| **Operator Confirmation** | Legal entity named in Agreement | `societies.operator_name`, `operator_address`, `operator_confirmed_at` |

---

### **Stage 2: Founding Committee** (President, Secretary, Treasurer)
Each office-bearer requires:
| Document | Purpose | Storage |
|----------|---------|---------|
| **Election Minutes** (signed) | Proof of election | Stored as evidence file (`evidence_hash` in `committee_offices`) |
| **Resolution Reference** | Election resolution number | `committee_offices.resolution_ref` |
| **Signature Image** | For Agreement signing | Compressed WebP in `committee_offices.signature_image` |
| **Flat/Unit Details** | Links office to apartment | `apartments.flat_number`, `owner_name`, `apartment_size` |
| **Contact Info** | Login & communication | `users.email`, `users.password_hash`, `users.phone` |

> **Note**: The system also captures a **Grievance Officer** (DPDP compliance) with name, email, phone — stored on `societies` table.

---

### **Stage 3: Setup Wizard** (Draft Declarations — *not yet posted*)
All captured in `onboarding_declarations.declaration_json`:
- Society details (address, email, phone, **state**, **constitution** — AOA/REG_SOCIETY/COOP/GENERIC)
- Legal regime (state-specific rules auto-resolved)
- Fund structure (sinking, repair, corpus rates)
- TDS configuration (TAN, section-wise rates) — *if applicable*
- GST configuration (GSTIN, CGST/SGST rates) — *if applicable*
- Apartment charges (billing basis, rate, due day, interest)
- Vendor payment terms (1-day, 7-day, 1-month)
- Chart of accounts & opening balances (brought-forward)
- Accounting start date (`calc_start_date`)

---

### **Stage 4: Agreement** (Sealed Annexes A–E + 4 Signatures)
The **Agreement PDF** (`society_agreements`) embeds five sealed annexes, each with SHA-256:

| Annex | Code | Content |
|-------|------|---------|
| **A** | Regime | Legal regime, fund rules, TDS/GST applicability, cash limits |
| **B** | Review | CA review letter, audited statements, cash-count certificate, CA rates letter |
| **C** | Opening Position | All Setup Wizard declarations (rates, charges, accounts, BF) |
| **D** | Data Protection | Privacy notices, grievance officer, DPDP compliance |
| **E** | Source-Documents Index | Hash-index of every uploaded evidence file (minutes, signatures, certificates) |

**Signatures required** (default policy, customizable via `signer_policy`):
1. President
2. Secretary  
3. Treasurer
4. Platform (master admin)

Each signature records: office, timestamp, item SHA-256, method (password / aadhaar_eSign / DSC / paper).

---

### **Stage 5: Enrollment** (Post-Activation)
| Document | Purpose |
|----------|---------|
| **Owner Enrollment** | Each flat: privacy notice acceptance, KYC (ID proof, photo), mobile, alt contact |
| **Vendor Enrollment** | PAN, GSTIN, MSME/Udyam, RCM category, service type, payment terms |
| **Security Staff** | ID proof, photo, joining date, shift, salary |
| **Employees** (EPF/ESIC) | PAN, UAN, ESIC, designation, department, basic salary |

All enrolments create `users` records with `must_change_password=TRUE`.

---

### **Stage 6: Adoption**
| Document | Purpose |
|----------|---------|
| **Bye-Laws Adoption** | Formal adoption recorded (Annex G) |
| **Historical Resolutions** | Pre-onboarding resolutions captured |
| **General Body Meetings** | Minutes, resolutions, voting tallies |
| **Polls** | Titles, choices, quorum/majority rules, declared results |

Supplementary annexes **F (Enrollment), G (Bye-law Adoption), H (Advisers)** are sealed post-activation, chained to the Agreement hash.

---

### **Stage 7: Adviser Access**
| Document | Purpose |
|----------|---------|
| **Auditor Appointment** | Name, firm, membership number, scope, term, authorising resolution |
| **CA Appointment** | Same structure |
| **Advocate Appointment** | Same structure |

Creates read-only `adviser` logins.

---

### **Ongoing Operational Documents** (Post-Onboarding)
| Category | Examples |
|----------|----------|
| **Financial** | Receipts, expenses, fund withdrawals, journal entries, FY close |
| **Compliance** | TDS challans, GST returns (GSTR-1/3B), MSME 45-day tracking |
| **Governance** | Meeting minutes, resolutions, polls, AGM/EGM records |
| **NOCs** | No Objection Certificates for flats (resale, mortgage, renovation) |
| **Agreements** | Vendor contracts, AMC, service agreements |

---

### **Key Database Tables for Document Tracking**
| Table | Purpose |
|-------|---------|
| `societies` | Core registration, PAN/TAN/GSTIN, onboarding state, operator details |
| `onboarding_declarations` | Stage 3 draft (editable until sealing) |
| `onboarding_annexes` | Stages 4 sealed annexes A–E (immutable once sealed) |
| `onboarding_supplementary_annexes` | Stages 5–7 annexes F–H (chained to Agreement) |
| `committee_offices` | Office-bearers, evidence hashes, signatures |
| `issued_documents` | Archive of every issued PDF (Agreements, NOCs) with SHA-256 verification |
| `signed_records` | Cryptographic seal of every signed record (NOC, Agreement, resolutions, etc.) |
| `signer_policy` | Per-society customization of who must sign what |

---

### **File Storage Structure**
```
app/assets/
└── <society_id>/
    ├── evidence/           # Election minutes, certificates (SHA-256 named)
    ├── signatures/         # Office-bearer signatures (WebP, <50KB)
    ├── agreements/         # Agreement PDFs (agreement_no_hash.pdf)
    └── NOCs/               # NOC PDFs (certificate_no_hash.pdf)
```

Every stored file is **verified on write** (temp file → rename → re-hash) and **verified on read** (re-hash before serving). Any mismatch = `missing` or `altered` status, never served.

---

### **Summary Checklist for a New Society**
| ✅ | Document / Action |
|----|-------------------|
| 1 | Registration certificate (PDF) + PAN/TAN/GSTIN |
| 2 | Operator legal entity confirmed by admin |
| 3 | Election minutes (PDF/PNG/JPG) for President, Secretary, Treasurer |
| 4 | Resolution references for each election |
| 5 | Signature images (PNG/JPG/WebP) for each office-bearer |
| 6 | Flat numbers, owner names, areas for each office-bearer |
| 7 | Email + temporary password for each office-bearer login |
| 8 | Grievance officer details (name, email, phone) |
| 9 | Society address, state, constitution (AOA/REG_SOCIETY/COOP/GENERIC) |
| 10 | Fund rates (sinking, repair, corpus) |
| 11 | TDS config (TAN, section rates) — if applicable |
| 12 | GST config (GSTIN, CGST/SGST) — if applicable |
| 13 | Apartment charge rules (basis, rate, due day, interest) |
| 14 | Vendor payment terms |
| 15 | Chart of accounts + opening balances (brought-forward) |
| 16 | CA review letter, audited statements, cash-count, CA rates letter (Annex B) |
| 17 | Four signatures on Agreement (President, Secretary, Treasurer, Platform) |
| 18 | Post-activation: enrol all owners, vendors, guards, staff with privacy notices |
| 19 | Adopt bye-laws, record historical resolutions (Annex G) |
| 20 | Appoint auditor, CA, advocate (Annex H) |

The system enforces **sequential gating** — you cannot proceed to Stage *n+1* until Stage *n* is complete (validated by `onboarding_state` and `onboarding_phase`).
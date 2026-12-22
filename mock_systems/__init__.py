"""Mock client systems: claims management, policy administration, document store.

Synthetic stand-ins for the insurer's three systems, honouring M2-design/contracts/contracts.md.
Replace with the real systems (or the client's sandbox) by pointing CLAIMS_API_URL /
POLICY_API_URL / DOCUMENTS_API_URL elsewhere; ClaimSense code does not change.

Source: architecture.md "Box by box" (Client system mocks: "same contracts the real ones must honour");
M1 integrations.md (the three systems); problem-statement.md constraint ("Only synthetic data is allowed");
risk-register.md #1 (build on synthetic fixtures so a slow client review delays sign-off, not work).
"""

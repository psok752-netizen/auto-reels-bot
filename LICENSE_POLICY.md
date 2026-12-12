# License policy

YouTube public availability or metadata is not a reusable rights grant.
Every source requires a persisted `LicenseRecord` containing:

- source URL and owner/rights holder
- license type and evidence/proof URL
- commercial-use permission
- modification permission
- attribution requirements
- approval status, approver, and timestamps
- optional expiration and revocation state
- review history recording submissions, approvals, rejections, and revocations

The database record is required before external download and checked again
immediately before publishing. Candidate metadata alone is never sufficient.
A missing, pending, expired, revoked, noncommercial, or modification-denying
record is rejected. Human approval is also required for each job.

The dashboard submits licenses in `PENDING` state. A reviewer must inspect the
source, terms, evidence, and permissions before approving. Rejected/revoked
records can be corrected and resubmitted, with review history retained.

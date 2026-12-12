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

The license is checked before download and again immediately before publishing.
A missing, pending, expired, revoked, noncommercial, or modification-denying
record is rejected. Human approval is also required for each job.

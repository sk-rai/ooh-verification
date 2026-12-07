# Local Android v2 vendor authentication and enrollment

The vendor OTP and device-login success responses add `tenant_id` and
`vendor_id` from the authenticated vendor row. Store those values atomically
with the token. The vendor code is the global primary key of `vendors`, so the
isolation scenario uses a distinct synthetic vendor code in each tenant and
also checks that each code fails when submitted in the other tenant.

## Tenant selection on the emulator

Use a localhost-only Android setting to supply the configured synthetic tenant
UUID before sign-in at `http://127.0.0.1:8003/`. Apply `X-Tenant-ID` to
`POST /api/auth/vendor/request-otp`, `/verify-otp`, `/challenge` and
`/device-login`. Localhost falls back to the default tenant when the header is
absent. Scope `/register-device`, when used for device login, with the same
header. Send the confirmed header with authenticated `/inspection-device`, v2
discovery, package, capture and submit calls. The enrollment handler scopes its
key write to the authenticated vendor and the OTP proof, independently of the
header. A missing or mismatched confirmed session identity should hold local
work until the same account is verified. Never let a previous account's saved
header override the tenant explicitly chosen for a new local sign-in.

## Wire fields and recovery

- OTP verification accepts `vendor_id`, `phone_number`, `otp`, `device_id`, and
  `request_inspection_enrollment: true`. The success envelope is `access_token`,
  `token_type`, `expires_in`, `tenant_id`, `vendor_id`, and, when requested and
  issued, `inspection_enrollment_proof`.
- Device login accepts `vendor_id`, `device_id`, `challenge`, and `signature`.
  The success envelope is `access_token`, `token_type`, `expires_in`,
  `tenant_id`, and `vendor_id`. Enrolling an inspection key and registering a
  key for legacy device login are separate operations.
- `POST /api/auth/vendor/inspection-device` takes the signed-in vendor token
  and `device_id`, `enrollment_proof`, `public_key`, and `proof_signature`.
  Use a PEM SubjectPublicKeyInfo P-256 public key and base64 DER ECDSA/SHA-256
  signature over the exact UTF-8 proof string. The one-use proof expires after
  five minutes and binds the tenant, vendor, and device. HTTP 201 returns
  `key_id` and `key_fingerprint`.

Persist the inspection `key_id` and fingerprint with the Android Keystore alias
and confirmed tenant, vendor and device. On later OTP or device sign-in,
recover that mapping locally and verify the public key fingerprint. Neither
login returns the inspection key ID. If the mapping is lost, use a fresh OTP
with enrollment requested. Enrollment currently creates a new server key ID
and retires the older row, even for the same fingerprint. Hold any in-flight
attempt that cannot safely be reconciled. Keep saved finalize and submit
requests byte-for-byte for exact retries.

Force-stop and session expiry alone do not rotate or revoke the inspection key.
The server checks eligibility against trusted original-byte admission time and
the reservation deadline. An older unrevoked key can still qualify for bytes
admitted during its validity window. Bytes first admitted after retirement
cannot qualify under the retired key ID. Local shutter time does not establish
admission. Recapture or recovery requires the applicable evidence policy.

## Acceptance startup

Wait for the APK before running `test_pipeline_authoring.py --seed-android
--database "$db"`. Use the current migrated disposable database
`tc_gate2_correction_032_20261206_180031_728` on PostgreSQL port 55482 for both
the seeder and server. Set `DATABASE_URL` accordingly. The older
`trustcapture_gate2_test` database lacks columns used by the current lab API.
The seeder verifies the
published package, emits IDs in issued order and asserts zero reservations,
receipts, submissions and inspection keys. Its second tenant has its own
synthetic vendor for the isolation check. Keep the output private because it
contains the synthetic login phone numbers.

Start the patched lab API with the loopback command in
[assignment discovery](assignment-discovery.md), substituting the disposable
database above and a fresh private filesystem root. Keep the existing server on
WSL port 8003 intact. Use a free WSL port such as 8004 and reverse emulator
`tcp:8003` to that host port once it is reachable from the ADB host. Use a private
server log and an isolated environment without SMS provider credentials.
Retrieve the OTP after requesting it using the private database lookup below.
Use psql's interactive prompt for the fixture phone and keep the result out of
shared logs and messages.

```sql
\prompt 'Synthetic vendor phone: ' fixture_phone
SELECT otp FROM otp_codes
WHERE phone_number = :'fixture_phone' AND expires_at > (now() AT TIME ZONE 'UTC');
```

The real auth regression runs against a separate disposable `032` database
using `test_pipeline_vendor_session.py`. It replaces SMS delivery with an
in-memory test double and exercises OTP creation and verification, signed
device challenge, wrong-tenant denial, enrollment, and key eligibility.
